"""Quality Gate runner: python tools operations."""

from __future__ import annotations

import hashlib
import os
import platform
import sys
import tempfile
import time
from contextlib import AbstractContextManager, nullcontext
from dataclasses import replace
from math import ceil
from pathlib import Path
from typing import Literal

from .. import __version__
from ..core.contracts import CheckResult, Finding, Manifest, Status, redact
from ..core.python_scope import import_roots
from ..editing.edit_type_imports import _source_module_targets
from ..environments.edit_inputs import SourceFile
from ..environments.launcher import PreparedEnvironment
from ..environments.runtime import RuntimeIdentity, runtime_fingerprint
from ..environments.verification_evidence import engine_identity
from ..process import native_cache
from ..process.native_cache import (
	NativeToolCacheError,
	NativeToolCacheIdentity,
	NativeToolCacheSelection,
)
from ..process.operation import OperationTimeoutError, current_operation
from . import runner_process
from .runner_domain import (
	_PYTHON_MODULE_COMMAND_LENGTH,
	EXIT_UNCHECKED,
	MAX_COMMAND_OUTPUT_CHARS,
	PythonComponent,
	QualityGateError,
	_OperationResults,
)
from .runner_process import _remaining, _ruff_environment

_MAX_TOOL_COMMAND_BYTES = 24_000


class PythonToolTimeoutError(OperationTimeoutError):
	"""An interrupted batch sequence with completed diagnostic evidence."""

	def __init__(self, timeout: OperationTimeoutError, failure: QualityGateError) -> None:
		super().__init__(str(timeout))
		self.failure = failure


def _command_bytes(command: list[str]) -> int:
	return sum(len(os.fsencode(argument)) + 1 for argument in command)


def run_python_tool(
	command: list[str], root: Path, environment: dict[str, str], *, timeout: float
) -> None:
	"""Preserve every target while bounding argument bytes."""
	if _command_bytes(command) <= _MAX_TOOL_COMMAND_BYTES:
		runner_process.run(command, root, environment, timeout=timeout)
		return
	deadline = time.monotonic() + timeout
	if "--config-file" in command:
		# argparse's @file syntax treats each line as one complete argument, including spaces.
		start = command.index("--config-file")
		cache = Path(environment["MYPY_CACHE_DIR"])
		cache.mkdir(parents=True, exist_ok=True)
		with tempfile.TemporaryDirectory(prefix="arguments-", dir=cache) as directory:
			arguments = Path(directory) / "mypy.args"
			arguments.write_text("\n".join(command[start:]) + "\n", encoding="utf-8")
			runner_process.run(
				[*command[:start], f"@{arguments}"],
				root,
				environment,
				timeout=_tool_timeout(deadline),
			)
		return
	_run_ruff_batches(command, root, environment, deadline)


def _tool_timeout(deadline: float) -> float:
	remaining = deadline - time.monotonic()
	return min(remaining, _remaining(deadline, ceil(remaining)))


def _ruff_batches(command: list[str]) -> list[list[str]]:
	"""Keep exact file targets, including names beginning with a dash."""
	start = command.index("--config") + 2
	prefix = command[:start]
	options = [argument for argument in command[start:] if argument == "--no-cache"]
	targets = [argument for argument in command[start:] if argument != "--no-cache"]
	chunk = [*prefix, *options, "--"]
	base = chunk.copy()
	batches = []
	for target in targets:
		if _command_bytes([*base, target]) > _MAX_TOOL_COMMAND_BYTES:
			raise QualityGateError(
				"Python target exceeds command transport bounds",
				check_id="runtime.command",
				exit_code=EXIT_UNCHECKED,
			)
		if _command_bytes([*chunk, target]) > _MAX_TOOL_COMMAND_BYTES:
			batches.append(chunk)
			chunk = base.copy()
		chunk.append(target)
	if chunk != base:
		batches.append(chunk)
	return batches


def _run_ruff_batches(
	command: list[str], root: Path, environment: dict[str, str], deadline: float
) -> None:
	# Ruff has no response-file interface. Aggregate every batch under the original check ID.
	message = ""
	exit_code = 0
	for chunk in _ruff_batches(command):
		try:
			runner_process.run(chunk, root, environment, timeout=_tool_timeout(deadline))
		except QualityGateError as error:
			exit_code = max(exit_code, error.exit_code)
			message = (message + "\n" + str(error))[:MAX_COMMAND_OUTPUT_CHARS]
		except OperationTimeoutError as error:
			if exit_code:
				raise PythonToolTimeoutError(
					error,
					QualityGateError(message, check_id="runtime.command", exit_code=exit_code),
				) from error
			raise
	if exit_code:
		raise QualityGateError(
			message,
			check_id="runtime.command",
			exit_code=exit_code,
		)


def _component_commands(
	actual_root: Path,
	manifest: Manifest,
	component: PythonComponent,
	prepared: PreparedEnvironment,
	component_index: int,
	python_executable: Path,
) -> list[tuple[str, list[str], int]]:
	prefix = f"python.component_{component_index}"
	arguments = (
		list(component.analysis_targets)
		if component.analysis_targets is not None
		else [str(component.path.relative_to(actual_root))]
	)
	commands: list[tuple[str, list[str], int]] = [
		(
			f"{prefix}.ruff",
			[
				*runner_process._tool_command(prepared, python_executable, "ruff"),
				"check",
				"--config",
				str(prepared.policy_root / "quality_gate" / "policy" / "ruff.toml"),
				*arguments,
			],
			manifest.repository.command_timeout_seconds,
		),
		(
			f"{prefix}.format",
			[
				*runner_process._tool_command(prepared, python_executable, "ruff"),
				"format",
				"--check",
				"--config",
				str(prepared.policy_root / "quality_gate" / "policy" / "ruff.toml"),
				*arguments,
			],
			manifest.repository.command_timeout_seconds,
		),
	]
	if component.typecheck:
		declaration = manifest.python[component_index - 1]
		roots = import_roots(declaration)
		mypy_arguments = arguments
		if (roots or declaration.stub_roots) and component.analysis_targets is not None:
			sources = [
				SourceFile(path, (actual_root / path).read_bytes(), "") for path in arguments
			]
			stubs = tuple(f"{declaration.path}/{root}" for root in declaration.stub_roots)
			modules = _source_module_targets(
				sources, (declaration.path, *roots), stubs, repository_root=actual_root
			)
			mypy_arguments = [f"--module={module}" for module in modules]
		commands.append(
			(
				f"{prefix}.mypy",
				[
					*runner_process._tool_command(prepared, python_executable, "mypy"),
					"--config-file",
					str(prepared.policy_root / "quality_gate" / "policy" / "mypy.ini"),
					*mypy_arguments,
				],
				manifest.repository.command_timeout_seconds,
			)
		)
	return commands


def _mypy_import_environment(
	environment: dict[str, str],
	check_id: str,
	root: Path,
	manifest: Manifest | None,
	component_index: int | None,
) -> None:
	if not check_id.endswith(".mypy") or manifest is None or component_index is None:
		return
	declaration = manifest.python[component_index - 1]
	roots = import_roots(declaration)
	if roots or declaration.stub_roots:
		environment["MYPYPATH"] = os.pathsep.join(
			str(root / path)
			for path in (
				".",
				declaration.path,
				*roots,
				*(f"{declaration.path}/{stub}" for stub in declaration.stub_roots),
			)
		)


def _native_tool_configuration(
	check_id: str,
) -> tuple[Literal["ruff", "mypy"], str, str] | None:
	"""Map one native check to its tool, policy file, and cache environment key."""
	if check_id.endswith((".ruff", ".format")):
		return "ruff", "ruff.toml", "RUFF_CACHE_DIR"
	if check_id.endswith(".mypy"):
		return "mypy", "mypy.ini", "MYPY_CACHE_DIR"
	return None


def _native_cache_identity(
	actual_root: Path,
	check_id: str,
	command: list[str],
	prepared: PreparedEnvironment,
	component: PythonComponent,
	component_index: int,
) -> NativeToolCacheIdentity | None:
	"""Build a snapshot-independent key for one exact pinned native tool command."""
	tool_configuration = _native_tool_configuration(check_id)
	if tool_configuration is None:
		return None
	tool_name, configuration_name, _environment_key = tool_configuration
	engine = engine_identity(Path(__file__).parents[1], version=__version__)
	if engine is None:
		return None

	release_manifest = getattr(prepared, "release_manifest", None)
	tools = getattr(release_manifest, "tools", ())
	tool = next(
		(item for item in tools if getattr(item, "name", "").casefold() == tool_name),
		None,
	)
	runtime_identities = getattr(prepared, "runtime_identities", ())
	if tool is None or len(runtime_identities) < component_index:
		return None
	runtime_identity_value = runtime_identities[component_index - 1]
	if not isinstance(runtime_identity_value, RuntimeIdentity):
		return None
	policy_root = getattr(prepared, "policy_root", None)
	cache_root = getattr(prepared, "cache_root", None)
	if not isinstance(policy_root, Path) or not isinstance(cache_root, Path):
		return None
	configuration = policy_root / "quality_gate" / "policy" / configuration_name
	try:
		policy_digest = hashlib.sha256(configuration.read_bytes()).hexdigest()
		import_root = component.path.relative_to(actual_root).as_posix()
	except OSError:
		return None
	except ValueError:
		return None

	repository_identity = _native_cache_repository_identity(runtime_identity_value.repository)
	cache_runtime_identity = replace(
		runtime_identity_value,
		repository=repository_identity,
	)
	normalized_options = _normalized_native_tool_options(
		command, tool_name, configuration_name, policy_digest
	)

	return NativeToolCacheIdentity(
		repository=repository_identity,
		engine=engine,
		runtime_fingerprint=runtime_fingerprint(cache_runtime_identity),
		tool=tool_name,
		tool_version=tool.version,
		tool_digest=tool.sha256,
		policy_release=prepared.release_manifest.version,
		policy_digest=policy_digest,
		platform=f"{sys.platform}-{platform.machine().casefold()}",
		python_version=runtime_identity_value.python_version,
		effective_options=tuple(normalized_options),
		import_roots=(import_root,),
	)


def _native_cache_repository_identity(repository: str) -> str:
	"""Use a Git common directory to identify linked worktrees as one source repo."""
	repository_root = Path(repository)
	git_path = repository_root / ".git"
	try:
		if git_path.is_dir():
			return str(git_path.resolve())
		if not git_path.is_file():
			return str(repository_root.resolve())

		git_pointer = git_path.read_text(encoding="utf-8").strip()
		git_dir_text = git_pointer.partition(":")
		if git_dir_text[0].casefold() != "gitdir":
			return str(repository_root.resolve())
		git_dir = Path(git_dir_text[2].strip())
		if not git_dir.is_absolute():
			git_dir = repository_root / git_dir
		git_dir = git_dir.resolve()
		common_dir_file = git_dir / "commondir"
		if not common_dir_file.is_file():
			return str(git_dir)
		common_dir = Path(common_dir_file.read_text(encoding="utf-8").strip())
		if not common_dir.is_absolute():
			common_dir = git_dir / common_dir
		return str(common_dir.resolve())
	except (OSError, RuntimeError, UnicodeError, ValueError):
		return str(repository_root.resolve())


def _normalized_native_tool_options(
	command: list[str],
	tool_name: Literal["ruff", "mypy"],
	configuration_name: str,
	policy_digest: str,
) -> list[str]:
	arguments = command[1:]
	if (
		len(command) >= _PYTHON_MODULE_COMMAND_LENGTH
		and command[1] == "-m"
		and command[2] == tool_name
	):
		arguments = command[_PYTHON_MODULE_COMMAND_LENGTH:]
	normalized_options: list[str] = []
	configuration_next = False
	for argument in arguments:
		if configuration_next:
			normalized_options.append(f"<policy:{configuration_name}:{policy_digest}>")
			configuration_next = False
		elif argument in {"--config", "--config-file"}:
			normalized_options.append(argument)
			configuration_next = True
		else:
			normalized_options.append(argument.replace("\\", "/"))
	return normalized_options


def _command_error(
	check_id: str, error: NativeToolCacheError | QualityGateError
) -> QualityGateError:
	if isinstance(error, NativeToolCacheError):
		return QualityGateError(
			f"native tool source workspace is unavailable: {error.reason}",
			check_id=check_id,
			exit_code=EXIT_UNCHECKED,
			recovery_action="restore private tool execution and retry the quality gate",
		)
	error.check_id = check_id
	return error


def _record_command_result(
	check_id: str, run_errors: list[QualityGateError], run_outputs: dict[str, str]
) -> None:
	operation = current_operation()
	if operation is not None:
		operation.record_result(
			_command_results(
				[check_id],
				[error for error in run_errors if error.check_id == check_id],
				run_outputs,
			)[0]
		)


def _execute_commands(
	actual_root: Path,
	environment: dict[str, str],
	commands: list[tuple[str, list[str], int]],
	component_timeout: int,
	deadline: float,
	*,
	prepared: PreparedEnvironment | None = None,
	component: PythonComponent | None = None,
	component_index: int | None = None,
	manifest: Manifest | None = None,
) -> tuple[list[str], list[QualityGateError], dict[str, str]]:
	executed: list[str] = []
	run_errors: list[QualityGateError] = []
	run_outputs: dict[str, str] = {}
	operation = current_operation()
	scope_resolver = _OperationResults(actual_root)
	scope_resolver.manifest = manifest
	for check_id, command, timeout in commands:
		executed.append(check_id)
		stage = (
			nullcontext()
			if operation is None
			else operation.stage(
				check_id,
				scope_resolver.scope_for(check_id),
				check=True,
				process_required=True,
			)
		)
		try:
			with stage:
				try:
					tool_configuration = _native_tool_configuration(check_id)
					tool_environment_key = (
						tool_configuration[2] if tool_configuration is not None else None
					)
					identity = (
						_native_cache_identity(
							actual_root,
							check_id,
							command,
							prepared,
							component,
							component_index,
						)
						if prepared is not None
						and component is not None
						and component_index is not None
						and tool_environment_key is not None
						else None
					)
					selection_context: (
						AbstractContextManager[NativeToolCacheSelection | None] | None
					) = None
					if (
						identity is not None
						and prepared is not None
						and tool_environment_key is not None
					):
						private_path = Path(environment[tool_environment_key])
						selection_context = native_cache.NativeToolCache(prepared.cache_root).lease(
							identity, private_path, operation=operation
						)
					if selection_context is None:
						selection_context = nullcontext(None)
					with selection_context as selection:
						private_path = (
							Path(environment[tool_environment_key])
							if tool_environment_key is not None
							else actual_root
						)
						source_workspace = (
							native_cache.native_tool_source_workspace(
								selection,
								actual_root,
								private_path,
								operation=operation,
							)
							if selection is not None
							else nullcontext((None, actual_root))
						)
						with source_workspace as (effective_selection, command_root):
							if effective_selection is not None and operation is not None:
								operation.record_native_cache_selection(effective_selection)
							command_base_environment = dict(environment)
							if effective_selection is not None and tool_environment_key is not None:
								command_base_environment[tool_environment_key] = str(
									effective_selection.path
								)
							command_environment = (
								_ruff_environment(command_base_environment)
								if tool_configuration is not None
								and tool_configuration[0] == "ruff"
								else command_base_environment
							)
							_mypy_import_environment(
								command_environment,
								check_id,
								command_root,
								manifest,
								component_index,
							)
							run_python_tool(
								command,
								command_root,
								command_environment,
								timeout=_remaining(deadline, min(timeout, component_timeout)),
							)
				except (NativeToolCacheError, QualityGateError) as error:
					run_errors.append(_command_error(check_id, error))
		except OperationTimeoutError as error:
			if isinstance(error, PythonToolTimeoutError):
				run_errors.append(_command_error(check_id, error.failure))
			if not any(
				item.check_id == check_id and item.exit_code != EXIT_UNCHECKED
				for item in run_errors
			):
				run_errors.append(
					QualityGateError(
						str(error),
						check_id=check_id,
						exit_code=EXIT_UNCHECKED,
						recovery_action=(
							"inspect the current and last completed stages; "
							"restore the budget and retry"
						),
					)
				)
			_record_command_result(check_id, run_errors, run_outputs)
			raise
		_record_command_result(check_id, run_errors, run_outputs)
	return executed, run_errors, run_outputs


def _command_results(
	executed: list[str],
	run_errors: list[QualityGateError],
	_run_outputs: dict[str, str],
) -> list[CheckResult]:
	results: list[CheckResult] = []
	for check_id in executed:
		errors = [error for error in run_errors if error.check_id == check_id]
		status = Status.PASSED
		if errors:
			status = (
				Status.UNCHECKED
				if any(error.exit_code == EXIT_UNCHECKED for error in errors)
				else Status.FAILED
			)
		results.append(
			CheckResult(
				check_id=check_id,
				status=status,
				summary="check requires attention" if errors else "check passed",
				findings=tuple(Finding(message=redact(str(error))) for error in errors),
				recovery_action="restore verification and fix the reported finding, then retry"
				if errors
				else None,
			)
		)
	return results


def _mark_component_checks_not_run(
	results: _OperationResults,
	component: PythonComponent,
	component_index: int,
	prepared: PreparedEnvironment,
	reason: str,
) -> None:
	prefix = f"python.component_{component_index}"
	component_scope = component.path.relative_to(results.root).as_posix()
	for suffix in ("ruff", "format"):
		results.append_not_run(f"{prefix}.{suffix}", component_scope, reason)
	if component.typecheck:
		results.append_not_run(f"{prefix}.mypy", component_scope, reason)
