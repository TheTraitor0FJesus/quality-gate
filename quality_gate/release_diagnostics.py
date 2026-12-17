"""Bounded, redacted diagnostics for failed release verification."""

from __future__ import annotations

import json
import re
import traceback
from pathlib import Path
from typing import Any

from .core.output_redaction import redact
from .release_static_diagnostics import static_check_diagnostic_line, static_check_record

MAX_PYTEST_FAILURE_DIAGNOSTIC_BYTES = 12 * 1024
MAX_AUDIT_FAILURE_DIAGNOSTIC_BYTES = 12 * 1024
MAX_AUDIT_RECORD_BYTES = 64 * 1024
MAX_AUDIT_CHECKS = 256
MAX_AUDIT_EXCEPTION_FRAMES = 16
_AUDIT_FRAME_PART_COUNT = 3
_AUDIT_STATUSES = frozenset({"passed", "failed", "unchecked", "not_applicable", "waived"})
_AUDIT_CHECK_ID = re.compile(r"[a-z][a-z0-9_.-]{1,63}")
_EXCEPTION_TYPE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
_AUDIT_FRAME_FILE = re.compile(r"[A-Za-z0-9_.-]{1,128}")
_AUDIT_FRAME_NAME = re.compile(r"(?:[A-Za-z_][A-Za-z0-9_]{0,63}|<module>)")


def _tail_bytes(value: str, limit: int) -> str:
	return value.encode("utf-8")[-limit:].decode("utf-8", errors="replace")


def _read_result(evidence: Path) -> dict[str, Any] | None:
	try:
		with (evidence / "result.json").open("rb") as stream:
			data = stream.read(MAX_PYTEST_FAILURE_DIAGNOSTIC_BYTES + 1)
		if len(data) > MAX_PYTEST_FAILURE_DIAGNOSTIC_BYTES:
			return None
		result = json.loads(data)
	except (OSError, UnicodeError, ValueError, TypeError):
		return None
	return result if isinstance(result, dict) else None


def _read_component_log(evidence: Path, name: object, limit: int) -> str:
	if not isinstance(name, str) or re.fullmatch(r"component-[0-9]+\.log", name) is None:
		return ""
	path = evidence / name
	try:
		if path.is_symlink() or not path.resolve().is_relative_to(evidence.resolve()):
			return ""
		with path.open("rb") as stream:
			stream.seek(0, 2)
			size = stream.tell()
			stream.seek(max(0, size - limit))
			data = stream.read(limit)
	except OSError:
		return ""
	truncated = size > limit
	content = redact(data.decode("utf-8", errors="replace"))
	content = _tail_bytes(content, limit)
	if truncated:
		content += "\n  pytest log excerpt truncated"
	return content


def _component_diagnostic(evidence: Path, component: dict[str, Any], limit: int) -> list[str]:
	lines: list[str] = []
	name = component.get("name")
	status = component.get("status")
	if isinstance(name, str) and isinstance(status, str):
		lines.append(f"component {redact(name)}: {redact(status)}")
	reason = component.get("reason")
	if isinstance(reason, str):
		lines.append(f"  reason: {redact(reason)}")
	totals = component.get("totals")
	if isinstance(totals, dict):
		values = ", ".join(
			f"{key}={totals[key]}"
			for key in ("tests", "failures", "errors", "skipped")
			if isinstance(totals.get(key), int)
		)
		if values:
			lines.append(f"  totals: {values}")
	used = len("\n".join(lines).encode("utf-8")) + len(lines)
	remaining = max(0, limit - used)
	if not isinstance(status, str) or status not in {"failed", "error"}:
		return lines
	marker_size = len(b"\n  pytest log excerpt truncated")
	log = _read_component_log(evidence, component.get("log"), max(0, remaining - marker_size))
	if log:
		lines.extend(("  pytest log:", log))
	return lines


def pytest_failure_diagnostic(evidence: Path | None, stdout: str, stderr: str) -> str:
	"""Keep a useful explanation after the temporary release workspace is removed."""
	lines: list[str] = []
	if evidence is not None:
		result = _read_result(evidence)
		if result is not None:
			status = result.get("status")
			if isinstance(status, str):
				lines.append(f"pytest status: {redact(status)}")
			reason = result.get("reason")
			if isinstance(reason, str):
				lines.append(f"pytest reason: {redact(reason)}")
			components = result.get("components")
			if isinstance(components, list):
				for component in components:
					if isinstance(component, dict):
						remaining = max(
							0,
							MAX_PYTEST_FAILURE_DIAGNOSTIC_BYTES
							- len("\n".join(lines).encode("utf-8")),
						)
						component_lines = _component_diagnostic(evidence, component, remaining)
						lines.extend(component_lines)
	if not any("pytest log:" in line for line in lines):
		captured = redact((stdout + "\n" + stderr).strip())
		if captured:
			lines.append(_tail_bytes(captured, MAX_PYTEST_FAILURE_DIAGNOSTIC_BYTES))
	return _tail_bytes("\n".join(lines), MAX_PYTEST_FAILURE_DIAGNOSTIC_BYTES)


def _safe_integer(value: object) -> int | None:
	if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
		return value
	return None


def audit_exception_frames(error: BaseException) -> tuple[tuple[str, str, int], ...]:
	"""Return only bounded traceback locations, without source lines or exception text."""
	frames: list[tuple[str, str, int]] = []
	for frame, line in traceback.walk_tb(error.__traceback__):
		filename = Path(frame.f_code.co_filename).name
		function = frame.f_code.co_name
		if (
			_AUDIT_FRAME_FILE.fullmatch(filename) is not None
			and _AUDIT_FRAME_NAME.fullmatch(function) is not None
			and line > 0
		):
			frames.append((filename, function, line))
	return tuple(frames[-MAX_AUDIT_EXCEPTION_FRAMES:])


def _audit_verdict_record(verdict: object) -> dict[str, Any]:
	exit_code = getattr(verdict, "exit_code", None)
	results = getattr(verdict, "results", None)
	if _safe_integer(exit_code) not in {0, 1, 2} or not isinstance(results, (tuple, list)):
		return {"schema": 1, "kind": "unavailable"}
	counts = {status: 0 for status in sorted(_AUDIT_STATUSES)}
	checks: list[dict[str, Any]] = []
	for result in results:
		check_id = getattr(result, "check_id", None)
		status_value = getattr(getattr(result, "status", None), "value", None)
		if (
			not isinstance(check_id, str)
			or _AUDIT_CHECK_ID.fullmatch(check_id) is None
			or not isinstance(status_value, str)
			or status_value not in _AUDIT_STATUSES
		):
			continue
		counts[status_value] += 1
		check: dict[str, Any] = {"id": check_id, "status": status_value}
		if status_value in {"failed", "unchecked"}:
			findings = getattr(result, "findings", ())
			check["findings"] = len(findings) if isinstance(findings, (tuple, list)) else 0
			omitted = _safe_integer(getattr(result, "omitted_findings", None))
			if omitted:
				check["omitted_findings"] = omitted
			check.update(static_check_record(check_id, findings))
		checks.append(check)
	checks.sort(key=lambda check: (check["status"] not in {"failed", "unchecked"}, check["id"]))
	return {
		"schema": 1,
		"kind": "verdict",
		"exit_code": exit_code,
		"counts": counts,
		"checks": checks[:MAX_AUDIT_CHECKS],
		"omitted_checks": max(0, len(checks) - MAX_AUDIT_CHECKS),
	}


def _safe_exception_frame_record(frame: object) -> dict[str, Any] | None:
	if not isinstance(frame, (tuple, list)) or len(frame) != _AUDIT_FRAME_PART_COUNT:
		return None
	filename, function, line = frame
	safe_line = _safe_integer(line)
	if (
		not isinstance(filename, str)
		or _AUDIT_FRAME_FILE.fullmatch(filename) is None
		or not isinstance(function, str)
		or _AUDIT_FRAME_NAME.fullmatch(function) is None
		or safe_line is None
		or safe_line == 0
	):
		return None
	return {"file": filename, "function": function, "line": safe_line}


def _audit_exception_record(
	exception_type: str,
	exception_frames: object,
) -> dict[str, Any]:
	record: dict[str, Any] = {
		"schema": 1,
		"kind": "exception",
		"exception_type": exception_type,
	}
	if not isinstance(exception_frames, (tuple, list)):
		return record
	frames = [
		safe_frame
		for frame in exception_frames[-MAX_AUDIT_EXCEPTION_FRAMES:]
		if (safe_frame := _safe_exception_frame_record(frame)) is not None
	]
	if frames:
		record["exception_frames"] = frames
	return record


def write_audit_diagnostic(
	evidence: Path,
	*,
	verdict: object | None = None,
	exception_type: str | None = None,
	exception_frames: object = (),
	report_rendered: bool | None = None,
) -> None:
	"""Write only allowlisted verdict metadata, never report or finding text."""
	if verdict is not None:
		record = _audit_verdict_record(verdict)
	elif isinstance(exception_type, str) and _EXCEPTION_TYPE.fullmatch(exception_type):
		record = _audit_exception_record(exception_type, exception_frames)
	else:
		record = {"schema": 1, "kind": "unavailable"}
	if isinstance(report_rendered, bool):
		record["report_rendered"] = report_rendered
	data = json.dumps(record, sort_keys=True, separators=(",", ":")).encode("utf-8")
	if len(data) > MAX_AUDIT_RECORD_BYTES:
		data = b'{"schema":1,"kind":"unavailable"}'
	try:
		evidence.write_bytes(data)
	except OSError:
		return


def _bounded_audit_diagnostic(lines: list[str]) -> str:
	content = "\n".join(lines)
	encoded = content.encode("utf-8")
	if len(encoded) <= MAX_AUDIT_FAILURE_DIAGNOSTIC_BYTES:
		return content
	marker = b"\n... audit diagnostic truncated"
	limit = max(0, MAX_AUDIT_FAILURE_DIAGNOSTIC_BYTES - len(marker))
	return encoded[:limit].decode("utf-8", errors="ignore").rstrip() + marker.decode("ascii")


def _read_audit_record(evidence: Path | None) -> dict[str, Any] | None:
	if evidence is None:
		return None
	try:
		if evidence.is_symlink():
			return None
		with evidence.open("rb") as stream:
			data = stream.read(MAX_AUDIT_RECORD_BYTES + 1)
		if len(data) > MAX_AUDIT_RECORD_BYTES:
			return None
		record = json.loads(data)
	except (OSError, UnicodeError, ValueError, TypeError):
		return None
	if not isinstance(record, dict) or record.get("schema") != 1:
		return None
	return record


def _exception_frame_lines(frames: object) -> list[str]:
	if not isinstance(frames, list):
		return []
	lines = []
	for frame in frames:
		if not isinstance(frame, dict):
			continue
		filename = frame.get("file")
		function = frame.get("function")
		line = _safe_integer(frame.get("line"))
		if (
			isinstance(filename, str)
			and _AUDIT_FRAME_FILE.fullmatch(filename) is not None
			and isinstance(function, str)
			and _AUDIT_FRAME_NAME.fullmatch(function) is not None
			and line is not None
			and line > 0
		):
			lines.append(f"  {filename}:{function}:{line}")
	return lines


def _audit_exception_diagnostic(record: dict[str, Any]) -> str:
	exception_type = record.get("exception_type")
	if isinstance(exception_type, str) and _EXCEPTION_TYPE.fullmatch(exception_type):
		lines = [f"Quality Gate audit exited before a verdict ({exception_type})"]
	else:
		lines = ["audit exited before producing a safe verdict"]
	report_rendered = record.get("report_rendered")
	if isinstance(report_rendered, bool):
		lines.append(f"Audit report rendered: {'yes' if report_rendered else 'no'}")
	frames = _exception_frame_lines(record.get("exception_frames"))
	if frames:
		lines.append("Audit exception frames:")
		lines.extend(frames)
	return _bounded_audit_diagnostic(lines)


def _audit_count_line(counts: object) -> str | None:
	if not isinstance(counts, dict):
		return None
	values = []
	for status in sorted(_AUDIT_STATUSES):
		count = _safe_integer(counts.get(status))
		if count is not None and count > 0:
			values.append(f"{status}={count}")
	return "Observed results: " + ", ".join(values) if values else None


def _audit_check_line(check: object) -> str | None:
	if not isinstance(check, dict):
		return None
	check_id = check.get("id")
	status = check.get("status")
	if (
		not isinstance(check_id, str)
		or _AUDIT_CHECK_ID.fullmatch(check_id) is None
		or not isinstance(status, str)
		or status not in _AUDIT_STATUSES
	):
		return None
	line = f"  {check_id}: {status}"
	if status in {"failed", "unchecked"}:
		findings = _safe_integer(check.get("findings"))
		if findings is not None:
			line += f" (findings={findings}"
			omitted = _safe_integer(check.get("omitted_findings"))
			if omitted:
				line += f", omitted={omitted}"
			line += ")"
		line = static_check_diagnostic_line(check_id, check, line)
	return line


def _audit_check_lines(checks: object) -> list[str]:
	if not isinstance(checks, list):
		return []
	return [line for check in checks if (line := _audit_check_line(check)) is not None]


def _audit_verdict_diagnostic(record: dict[str, Any]) -> str:
	exit_code = _safe_integer(record.get("exit_code"))
	if exit_code not in {1, 2}:
		return "audit exited without a safe failed verdict"
	lines = [f"Quality Gate audit: exit code {exit_code}"]
	report_rendered = record.get("report_rendered")
	if isinstance(report_rendered, bool):
		lines.append(f"Audit report rendered: {'yes' if report_rendered else 'no'}")
	count_line = _audit_count_line(record.get("counts"))
	if count_line is not None:
		lines.append(count_line)
	checks = record.get("checks")
	if isinstance(checks, list):
		lines.append("Check statuses:")
		lines.extend(_audit_check_lines(checks))
	omitted_checks = _safe_integer(record.get("omitted_checks"))
	if omitted_checks:
		lines.append(f"  {omitted_checks} additional check records omitted")
	if len(lines) == 1:
		lines.append("No failed check metadata was available.")
	return _bounded_audit_diagnostic(lines)


def audit_failure_diagnostic(evidence: Path | None) -> str:
	"""Read and format a bounded audit verdict using check IDs and counts only."""
	record = _read_audit_record(evidence)
	if record is None:
		return "audit exited without a safe diagnostic record"
	kind = record.get("kind")
	if kind == "exception":
		return _audit_exception_diagnostic(record)
	if kind == "verdict":
		return _audit_verdict_diagnostic(record)
	return "audit exited without a safe diagnostic record"
