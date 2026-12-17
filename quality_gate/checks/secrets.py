"""Fail-closed, redaction-safe Gitleaks integration."""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from ..core.contracts import CheckResult, Finding, Manifest, Status, fingerprint_secret
from ..core.edit_protocol import FIRST_PRINTABLE_CHARACTER, MAX_TOOL_BYTES, EditError
from ..environments.distribution import ReleaseManifest
from ..environments.edit_inputs import Configuration
from ..process.edit_process import run_process
from ..process.operation import current_operation, run_probe
from .secret_configuration import (
	ScannerConfiguration,
	git_configuration,
	git_output,
	scanner_environment,
)

_SHA = re.compile(r"^[0-9a-fA-F]{7,64}$")
_HISTORY_OPTIONS = "--root -m --no-ext-diff --no-textconv"
_GITLEAKS = "gitleaks"
MAX_REFERENCE_LENGTH = 256


class PreparedScanner(Protocol):
	@property
	def policy_root(self) -> Path: ...

	@property
	def release_manifest(self) -> ReleaseManifest: ...


@dataclass(frozen=True, slots=True)
class _SecretFinding:
	finding: Finding
	fingerprint: str


def _unchecked(check_id: str, message: str) -> CheckResult:
	return CheckResult(
		check_id=check_id,
		status=Status.UNCHECKED,
		summary=message,
		findings=(
			Finding(
				message=message,
				action="restore the pinned Gitleaks tool and retry the quality gate",
			),
		),
		recovery_action="restore the pinned Gitleaks tool and retry the quality gate",
	)


def _scanner_path(prepared: PreparedScanner) -> Path | None:
	tools = getattr(getattr(prepared, "release_manifest", None), "tools", ())
	candidates = [tool for tool in tools if getattr(tool, "name", "").casefold() == _GITLEAKS]
	if len(candidates) != 1:
		return None
	policy_root = Path(prepared.policy_root).resolve()
	path = (policy_root / str(candidates[0].path)).resolve()
	if policy_root not in path.parents or path.suffix.casefold() == ".whl":
		return None
	return path if path.is_file() else None


def _run_scanner(
	command: list[str], root: Path, *, timeout: float, git_dir: str | None = None
) -> tuple[int, bytes]:
	"""Keep the unredacted fingerprint source only in bounded process memory."""
	try:
		environment = scanner_environment()
		if git_dir is not None:
			environment.update(GIT_DIR=git_dir, GIT_WORK_TREE=str(root))
		if timeout <= 0:
			raise EditError("deadline")
		operation = current_operation()
		if operation is None:
			code, report, diagnostics = run_process(
				command,
				root=root,
				environment=environment,
				deadline=time.monotonic() + timeout,
				own_tree=True,
			)
		else:
			code, report, diagnostics = operation.run_process(
				command,
				root=root,
				environment=environment,
				timeout_seconds=timeout,
				limit=MAX_TOOL_BYTES,
			)
		return (-1, b"") if diagnostics else (code, report)
	except (OSError, EditError):
		return -1, b""


def _safe_location(value: object, root: Path) -> str:
	if (
		not isinstance(value, str)
		or not value.strip()
		or any(ord(char) < FIRST_PRINTABLE_CHARACTER for char in value)
	):
		raise ValueError("scanner finding has no file")
	path = value.replace("\\", "/")
	try:
		candidate = Path(path)
		if candidate.is_absolute():
			candidate = candidate.resolve().relative_to(root.resolve())
	except (OSError, ValueError) as error:
		raise ValueError("scanner finding has an unsafe file") from error
	path = candidate.as_posix()
	if path in {"", "."} or path.startswith("../") or "/../" in f"/{path}":
		raise ValueError("scanner finding has an unsafe file")
	return path


def _line(value: object) -> int:
	if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
		raise ValueError("scanner finding has no valid line")
	return value


def _commit(value: object) -> str:
	if value in (None, ""):
		return ""
	if not isinstance(value, str) or not _SHA.fullmatch(value):
		raise ValueError("scanner finding has an unsafe commit")
	return value.lower()


def parse_secret_report(
	report: bytes, root: Path, *, include_commit: bool = False
) -> list[_SecretFinding]:
	"""Translate a bounded scanner report to locations and actual secret digests only."""
	if len(report) > MAX_TOOL_BYTES:
		raise ValueError("scanner report exceeds its memory limit")
	try:
		report_entries = json.loads(report.decode("utf-8"), object_pairs_hook=_report_object)
	except (UnicodeError, ValueError, RecursionError) as error:
		raise ValueError("scanner report is unavailable or malformed") from error
	if not isinstance(report_entries, list):
		raise ValueError("scanner report is not a list")
	findings: list[_SecretFinding] = []
	for item in report_entries:
		if not isinstance(item, dict):
			raise ValueError("scanner report contains an invalid finding")
		path = _safe_location(item.get("File", item.get("file")), root)
		line = _line(item.get("StartLine", item.get("start_line", item.get("Line"))))
		secret_value = item.get("Secret", item.get("secret"))
		if not isinstance(secret_value, str) or not secret_value:
			raise ValueError("scanner report does not contain a secret fingerprint source")
		commit = _commit(item.get("Commit", item.get("commit"))) if include_commit else ""
		target = f"{path}:{line}"
		if include_commit:
			if not commit:
				raise ValueError("history finding has no commit")
			target = f"{commit}:{target}"
		fingerprint = fingerprint_secret(secret_value)
		findings.append(
			_SecretFinding(
				Finding(
					path=target,
					message=f"secret detected (fingerprint: {fingerprint})",
					action=(
						"rotate or revoke the credential and remove it from the candidate/history"
					),
				),
				fingerprint,
			)
		)
	return findings


def _report_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
	result: dict[str, object] = {}
	for key, value in pairs:
		if key in result:
			raise ValueError("scanner report has duplicate object keys")
		result[key] = value
	return result


def _apply_waivers(
	check_id: str,
	summary: str,
	findings: list[_SecretFinding],
	manifest: Manifest,
) -> CheckResult:
	if not findings:
		return CheckResult(check_id, Status.PASSED, summary)
	remaining = [
		item
		for item in findings
		if manifest.resolve_waiver(check_id, item.finding.path, item.fingerprint) is None
	]
	if not remaining:
		return CheckResult(
			check_id,
			Status.WAIVED,
			f"{summary}; exact current waiver applies",
			waiver_target=findings[0].finding.path,
		)
	return CheckResult(
		check_id,
		Status.FAILED,
		summary,
		findings=tuple(item.finding for item in remaining),
		recovery_action=(
			"rotate or revoke the credential, remove it from the candidate/history, "
			"then retry the quality gate"
		),
	)


def _history_scan(
	scanner: Path,
	repository: Path,
	configuration: ScannerConfiguration,
	log_opts: str,
	deadline: float,
) -> tuple[int, bytes]:
	from ..environments.probe_environment import temporary_directory

	# Gitleaks also reads the source directory's ignore file. Keep both source and
	# cwd private; Git alone sees the original refs and object database.
	git_dir = os.fsdecode(
		git_output(repository, deadline, "rev-parse", "--absolute-git-dir")
	).removesuffix("\n")
	with temporary_directory(repository) as directory:
		source = Path(directory)
		configuration.materialize(source)
		command = scanner_command(scanner, source, mode="git")
		command.extend(["--log-opts", log_opts])
		return _run_scanner(command, source, timeout=deadline - time.monotonic(), git_dir=git_dir)


def _scan(
	root: Path,
	manifest: Manifest,
	prepared: PreparedScanner,
	*,
	check_id: str,
	candidate: Path | None = None,
	configuration: ScannerConfiguration | None = None,
	log_opts: str | None = None,
	timeout: float | None = None,
) -> CheckResult:
	scanner = _scanner_path(prepared)
	if scanner is None:
		return _unchecked(check_id, "pinned Gitleaks tool is unavailable")
	deadline = time.monotonic() + (timeout or manifest.repository.command_timeout_seconds)
	try:
		if log_opts is None:
			inputs = Configuration(root.resolve(strict=True))
			ScannerConfiguration.capture(inputs)
			command = scanner_command(scanner, root)
			returncode, report = _run_scanner(command, root, timeout=deadline - time.monotonic())
			inputs.assert_current()
		else:
			if configuration is None:
				configuration = (
					ScannerConfiguration.capture(Configuration(candidate.resolve(strict=True)))
					if candidate is not None
					else git_configuration(root, deadline)
				)
			returncode, report = _history_scan(scanner, root, configuration, log_opts, deadline)
	except (EditError, OSError, ValueError):
		return _unchecked(check_id, "Gitleaks configuration or history is unavailable")
	try:
		findings = parse_secret_report(report, root, include_commit=log_opts is not None)
	except ValueError:
		return _unchecked(check_id, "Gitleaks report is unavailable or malformed")
	if returncode < 0:
		return _unchecked(check_id, "Gitleaks could not complete within the time budget")
	if returncode not in {0, 1}:
		return _unchecked(check_id, "Gitleaks verification is unavailable")
	if (returncode == 1) != bool(findings):
		return _unchecked(check_id, "Gitleaks reported an unavailable or skipped target")
	return _apply_waivers(
		check_id,
		"no credentials detected" if not findings else "credentials detected",
		findings,
		manifest,
	)


def secret_push_commit_result(
	repository: Path,
	manifest: Manifest,
	prepared: PreparedScanner,
	commit: str,
	*,
	configuration: ScannerConfiguration,
	timeout: float,
) -> CheckResult:
	"""Scan every parent patch of one validated outgoing commit, including roots."""
	if not re.fullmatch(r"[0-9a-f]{40}", commit) or timeout <= 0:
		return _unchecked("secrets.history", "outgoing history is unavailable")
	return _scan(
		repository,
		manifest,
		prepared,
		check_id="secrets.history",
		configuration=configuration,
		log_opts=f"{_HISTORY_OPTIONS} --no-walk=unsorted {commit}",
		timeout=timeout,
	)


def scanner_command(
	scanner: Path, root: Path, *, mode: str = "dir", coverage: bool = False
) -> list[str]:
	"""Normal and edit candidates share the same scanner flags and report transport."""
	return [
		str(scanner),
		mode,
		"--no-banner",
		"--redact=0",
		"--log-level",
		"trace" if coverage else "error",
		"--no-color",
		"--report-format",
		"json",
		"--report-path",
		"-",
		"--exit-code",
		"1",
		str(root),
	]


def secret_candidate_result(
	root: Path, manifest: Manifest, prepared: PreparedScanner
) -> CheckResult:
	"""Scan the exact materialized candidate tree."""
	return _scan(root, manifest, prepared, check_id="secrets.candidate")


def _resolve_commit(repository: Path, reference: str, timeout: int) -> str | None:
	if not reference or len(reference) > MAX_REFERENCE_LENGTH or "\x00" in reference:
		return None
	refs = (reference, f"refs/remotes/origin/{reference}", f"refs/heads/{reference}")
	resolved: set[str] = set()
	for candidate in dict.fromkeys(refs):
		try:
			result = run_probe(
				[
					"git",
					"-C",
					str(repository),
					"rev-parse",
					"--verify",
					"--end-of-options",
					f"{candidate}^{{commit}}",
				],
				cwd=repository,
				environment=scanner_environment(),
				timeout=timeout,
			)
		except (OSError, subprocess.TimeoutExpired):
			return None
		if result.returncode:
			continue
		try:
			value = (
				result.stdout.strip().decode("ascii")
				if isinstance(result.stdout, bytes)
				else result.stdout.strip()
			)
		except UnicodeError:
			return None
		if not re.fullmatch(r"[0-9a-fA-F]{40}", value):
			return None
		resolved.add(value.lower())
	return next(iter(resolved)) if len(resolved) == 1 else None


def _is_shallow(repository: Path, timeout: int) -> bool:
	try:
		result = run_probe(
			["git", "-C", str(repository), "rev-parse", "--is-shallow-repository"],
			cwd=repository,
			environment=scanner_environment(),
			timeout=timeout,
		)
	except (OSError, subprocess.TimeoutExpired):
		return True
	if result.returncode:
		return True
	try:
		value = (
			result.stdout.strip().decode("ascii")
			if isinstance(result.stdout, bytes)
			else result.stdout.strip()
		)
	except UnicodeError:
		return True
	return value.casefold() != "false"


def secret_history_result(
	repository: Path,
	manifest: Manifest,
	prepared: PreparedScanner,
	*,
	base: str | None = None,
	head: str = "HEAD",
	candidate: Path | None = None,
) -> CheckResult:
	"""Scan the commits in one verified base-to-head range."""
	if not base:
		return CheckResult(
			"secrets.history",
			Status.NOT_APPLICABLE,
			"base-to-head history scan is not requested",
			recovery_action="provide a verified CI base reference when range scanning applies",
		)
	base_commit = _resolve_commit(repository, base, manifest.repository.command_timeout_seconds)
	head_commit = _resolve_commit(repository, head, manifest.repository.command_timeout_seconds)
	if (
		not base_commit
		or not head_commit
		or _is_shallow(repository, manifest.repository.command_timeout_seconds)
	):
		return _unchecked("secrets.history", "base-to-head history is unavailable or ambiguous")
	return _scan(
		repository,
		manifest,
		prepared,
		candidate=candidate,
		log_opts=f"{_HISTORY_OPTIONS} {base_commit}..{head_commit}",
		check_id="secrets.history",
	)


def secret_audit_result(
	repository: Path,
	manifest: Manifest,
	prepared: PreparedScanner,
	*,
	candidate: Path | None = None,
) -> CheckResult:
	"""Scan all reachable Git history for a migration baseline."""
	if _is_shallow(repository, manifest.repository.command_timeout_seconds):
		return _unchecked("secrets.audit", "complete Git history is unavailable")
	return _scan(
		repository,
		manifest,
		prepared,
		candidate=candidate,
		log_opts=f"{_HISTORY_OPTIONS} --all",
		check_id="secrets.audit",
	)
