from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
import tomllib
from pathlib import Path

from ..core.contracts import (
	DEFAULT_COMMAND_TIMEOUT_SECONDS,
	DEFAULT_GATE_TIMEOUT_SECONDS,
	CheckResult,
	Finding,
	Manifest,
	Status,
	load_manifest,
	redact,
)
from ..core.edit_protocol import EditError
from ..environments.launcher import PreparedEnvironment
from ..environments.runtime import RuntimeInspection
from ..process.operation import GateOperation, current_operation, run_probe
from . import runner_domain
from .runner_domain import (
	_LOGGER,
	DEFAULT_RUFF_THREADS,
	EXIT_UNCHECKED,
	MANIFEST_NAME,
	MAX_COMMAND_OUTPUT_BYTES,
	MAX_COMMAND_OUTPUT_CHARS,
	MAX_RUFF_THREADS,
	PROCESS_CLEANUP_TIMEOUT_SECONDS,
	RUFF_THREADS_ENV,
	OutputReadError,
	QualityGateError,
	decode_subprocess_output,
	emit,
)


def validate(root: Path | None = None) -> None:
	actual_root = runner_domain.repository_root(root)
	load_manifest(actual_root)
	emit(f"QUALITY GATE VALID (schema 2): {actual_root / MANIFEST_NAME}")


def required_documents_result(root: Path, manifest: Manifest) -> CheckResult:
	findings: list[Finding] = []
	unreadable = False
	for document in manifest.repository.required_documents:
		target = root / document
		try:
			if not target.is_file():
				findings.append(
					Finding(
						document,
						message="required document is missing",
						action=f"restore {document}",
					)
				)
			elif not target.read_bytes().strip():
				findings.append(
					Finding(
						document, message="required document is empty", action=f"restore {document}"
					)
				)
		except OSError:
			unreadable = True
			findings.append(
				Finding(
					document,
					message="required document is unreadable",
					action=f"restore {document}",
				)
			)
	return CheckResult(
		check_id="manifest.documents",
		status=(Status.UNCHECKED if unreadable else Status.FAILED if findings else Status.PASSED),
		summary="required documents satisfy the schema 2 contract"
		if not findings
		else "required documents are incomplete",
		findings=tuple(findings),
		recovery_action=(
			"restore access to every unreadable document and run check again"
			if unreadable
			else "restore every required document and run check again"
			if findings
			else None
		),
	)


def _run_bounded_subprocess(
	command: list[str],
	root: Path,
	environment: dict[str, str],
	timeout: float | None,
) -> tuple[int, str]:
	"""Run a subprocess while retaining only a bounded amount of output."""
	operation = current_operation()
	if operation is not None:
		try:
			code, output, diagnostics = operation.run_process(
				command,
				root=root,
				environment=environment,
				timeout_seconds=timeout,
				limit=MAX_COMMAND_OUTPUT_BYTES,
				truncate=True,
			)
		except EditError as error:
			if str(error) == "deadline":
				raise subprocess.TimeoutExpired(command, timeout or 0) from error
			raise OutputReadError("owned process output could not be collected") from error
		return code, decode_subprocess_output(output + diagnostics)
	return _run_legacy_subprocess(command, root, environment, timeout)


def _run_legacy_subprocess(
	command: list[str],
	root: Path,
	environment: dict[str, str],
	timeout: float | None,
) -> tuple[int, str]:
	"""Preserve standalone formatting/tool callers outside an owned Gate operation."""
	process = subprocess.Popen(
		command,
		cwd=root,
		env=environment,
		stdout=subprocess.PIPE,
		stderr=subprocess.STDOUT,
	)
	retained = bytearray()
	reader_errors: list[Exception] = []
	stdout = process.stdout
	if stdout is None:
		raise OutputReadError("subprocess output pipe is unavailable")

	def drain_output() -> None:
		try:
			while True:
				chunk = stdout.read(4096)
				if not chunk:
					return
				remaining = MAX_COMMAND_OUTPUT_BYTES - len(retained)
				if remaining > 0:
					retained.extend(chunk[:remaining])
		except (OSError, ValueError) as error:
			reader_errors.append(error)

	reader = threading.Thread(target=drain_output, daemon=True)
	reader.start()
	try:
		returncode = process.wait(timeout=timeout)
	except subprocess.TimeoutExpired:
		process.kill()
		process.wait(timeout=PROCESS_CLEANUP_TIMEOUT_SECONDS)
		reader.join(timeout=PROCESS_CLEANUP_TIMEOUT_SECONDS)
		raise
	reader.join(timeout=PROCESS_CLEANUP_TIMEOUT_SECONDS)
	if reader.is_alive():
		raise subprocess.TimeoutExpired(command, PROCESS_CLEANUP_TIMEOUT_SECONDS)
	if reader_errors:
		raise OutputReadError("subprocess output could not be read") from reader_errors[0]
	return returncode, decode_subprocess_output(bytes(retained))


def run(
	command: list[str],
	root: Path,
	environment: dict[str, str],
	*,
	timeout: float | None = None,
) -> str:
	"""Run one quality command and return its decoded standard output."""
	try:
		returncode, output = _run_bounded_subprocess(command, root, environment, timeout)
	except OSError as error:
		raise QualityGateError(
			f"{' '.join(command)} could not be executed: {error}",
			check_id="runtime.command",
			exit_code=EXIT_UNCHECKED,
			recovery_action="restore the required tool or runtime and retry the quality gate",
		) from error
	except subprocess.TimeoutExpired as error:
		raise QualityGateError(
			f"{' '.join(command)} timed out after {timeout:g} seconds",
			check_id="runtime.timeout",
			exit_code=2,
			recovery_action="inspect the command and retry within the declared time budget",
		) from error
	except OutputReadError as error:
		raise QualityGateError(
			f"{' '.join(command)} output could not be read",
			check_id="runtime.command",
			exit_code=EXIT_UNCHECKED,
			recovery_action="restore subprocess output handling and retry the quality gate",
		) from error
	if returncode:
		lower_detail = _bounded_output(output.strip()).casefold()
		detail = output
		missing_tool = any(
			f"no module named {tool_name}" in lower_detail
			for tool_name in ("ruff", "mypy", "biome")
		)
		detail = _bounded_output(redact(detail.strip())) or (f"Command exited with {returncode}.")
		raise QualityGateError(
			f"{' '.join(command)}\n\n{detail}",
			check_id="runtime.command",
			exit_code=EXIT_UNCHECKED if missing_tool else 1,
			recovery_action=(
				"restore the required tool in the verification runtime and retry the quality gate"
				if missing_tool
				else "fix the reported quality finding and retry the quality gate"
			),
		)
	return _bounded_output(output).strip()


def _bounded_output(value: str) -> str:
	"""Limit external command output retained by the gate."""
	if len(value) <= MAX_COMMAND_OUTPUT_CHARS:
		return value
	marker = "\n[output truncated]\n"
	available = MAX_COMMAND_OUTPUT_CHARS - len(marker)
	prefix = available // 2
	suffix = available - prefix
	return value[:prefix] + marker + value[-suffix:]


def _error_result(error: QualityGateError) -> CheckResult:
	status = Status.UNCHECKED if error.exit_code == EXIT_UNCHECKED else Status.FAILED
	return CheckResult(
		check_id=error.check_id,
		status=status,
		summary=redact(str(error)),
		findings=(Finding(message=redact(str(error))),),
		recovery_action=error.recovery_action,
	)


def _remaining(deadline: float, timeout: int) -> float:
	operation = current_operation()
	if operation is not None:
		return operation.remaining(float(timeout))
	remaining = min(float(timeout), deadline - time.monotonic())
	if remaining <= 0:
		raise QualityGateError(
			"quality gate exceeded its overall time budget",
			check_id="runtime.gate_timeout",
			exit_code=2,
			recovery_action="inspect slow checks and retry within the gate time budget",
		)
	return remaining


def _snapshot_candidate_identity(snapshot: object) -> str:
	"""Read the snapshot module's public identity without interpreting its storage."""
	identity = getattr(snapshot, "index_identity", None)
	if isinstance(identity, str):
		return identity
	return "staged Git index identity unavailable"


def _configure_operation_budget(repository: Path, operation: GateOperation) -> None:
	"""Read staged time limits without restarting the operation clock."""
	try:
		result = run_probe(
			["git", "-C", str(repository), "show", f":{MANIFEST_NAME}"],
			cwd=repository,
			timeout=operation.command_timeout_seconds,
		)
	except (OSError, subprocess.TimeoutExpired):
		return
	if result.returncode:
		return
	try:
		value = tomllib.loads(result.stdout.decode("utf-8"))
	except (UnicodeError, tomllib.TOMLDecodeError):
		return
	repository_table = value.get("repository")
	defaults = repository_table.get("defaults") if isinstance(repository_table, dict) else None
	if not isinstance(defaults, dict):
		return
	gate_timeout = defaults.get("gate_timeout_seconds", DEFAULT_GATE_TIMEOUT_SECONDS)
	command_timeout = defaults.get("command_timeout_seconds", DEFAULT_COMMAND_TIMEOUT_SECONDS)
	if isinstance(gate_timeout, bool) or not isinstance(gate_timeout, int) or gate_timeout <= 0:
		gate_timeout = DEFAULT_GATE_TIMEOUT_SECONDS
	if (
		isinstance(command_timeout, bool)
		or not isinstance(command_timeout, int)
		or command_timeout <= 0
	):
		command_timeout = DEFAULT_COMMAND_TIMEOUT_SECONDS
	operation.configure_budget(float(gate_timeout), command_timeout)


def _ci_history_refs(base: str | None, head: str | None) -> tuple[str | None, str]:
	"""Resolve pull-request commit SHAs from GitHub event data when available."""
	event_path = os.environ.get("GITHUB_EVENT_PATH")
	event_base: str | None = None
	event_head: str | None = None
	if event_path:
		try:
			event = json.loads(Path(event_path).read_text(encoding="utf-8"))
			pull_request = event.get("pull_request", {})
			base_data = pull_request.get("base", {})
			head_data = pull_request.get("head", {})
			if isinstance(base_data, dict) and isinstance(base_data.get("sha"), str):
				event_base = base_data["sha"]
			if isinstance(head_data, dict) and isinstance(head_data.get("sha"), str):
				event_head = head_data["sha"]
		except (OSError, UnicodeError, json.JSONDecodeError, AttributeError):
			_LOGGER.debug("GitHub event payload is unavailable", exc_info=True)
	return (
		base or event_base or os.environ.get("GITHUB_BASE_REF"),
		head or event_head or os.environ.get("GITHUB_SHA") or "HEAD",
	)


def _ruff_environment(environment: dict[str, str]) -> dict[str, str]:
	raw = os.environ.get(RUFF_THREADS_ENV)
	if raw is None:
		threads = DEFAULT_RUFF_THREADS
	elif not re.fullmatch(r"[0-9]{1,2}", raw) or not 1 <= int(raw) <= MAX_RUFF_THREADS:
		raise QualityGateError(
			f"{RUFF_THREADS_ENV} must be an integer from 1 through {MAX_RUFF_THREADS}",
			check_id="runtime.ruff_threads",
			exit_code=EXIT_UNCHECKED,
			recovery_action=(
				f"set {RUFF_THREADS_ENV} to a whole number from 1 through {MAX_RUFF_THREADS}"
			),
		)
	else:
		threads = int(raw)
	return environment | {"RAYON_NUM_THREADS": str(threads)}


def _runtime_python(prepared: PreparedEnvironment, component_index: int) -> Path:
	try:
		inspection = prepared.runtimes[component_index - 1]
	except IndexError as error:
		raise QualityGateError(
			f"runtime is unavailable for Python component {component_index}",
			check_id=f"python.component_{component_index}.runtime",
			exit_code=EXIT_UNCHECKED,
			recovery_action="run setup and retry the quality gate",
		) from error
	if (
		not inspection.current
		or inspection.python is None
		or (isinstance(inspection, RuntimeInspection) and not inspection.intact())
	):
		raise QualityGateError(
			f"runtime is unavailable for Python component {component_index}: "
			f"{inspection.reason or 'runtime is stale'}",
			check_id=f"python.component_{component_index}.runtime",
			exit_code=EXIT_UNCHECKED,
			recovery_action="run setup and retry the quality gate",
		)
	return inspection.python


def _tool_command(prepared: PreparedEnvironment, python: Path, name: str) -> list[str]:
	release_manifest = getattr(prepared, "release_manifest", None)
	if release_manifest is not None:
		for tool in release_manifest.tools:
			if tool.name == name:
				if tool.path.lower().endswith(".whl"):
					return [str(python), "-m", name]
				return [str(prepared.policy_root / tool.path)]
	return [str(python), "-m", name]
