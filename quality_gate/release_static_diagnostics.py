"""Allowlisted file locations and categories for static release-check failures."""

from __future__ import annotations

import re
from typing import Any

MAX_AUDIT_STATIC_DETAILS = 12
MAX_AUDIT_STATIC_PATH_LENGTH = 1024
MAX_AUDIT_STATIC_LINE = 999_999_999
MAX_AUDIT_STATIC_LOCATION_LENGTH = 256
MAX_AUDIT_STATIC_FRAMES = 8
_AUDIT_STATIC_MARKERS = frozenset(
	{
		"source-file",
		"error-marker",
		"empty-output",
		"output-truncated",
		"traceback-header",
		"traceback-hint",
		"traceback-unparsed-frame",
		"unclassified",
		"no-message",
	}
)
_AUDIT_MYPY_CATEGORIES = frozenset(
	{
		"bad-config",
		"cache-error",
		"invalid-invocation",
		"missing-module",
		"no-message",
		"no-source-files",
		"other-error",
		"source-error",
		"timeout",
		"tool-crash",
	}
)
_AUDIT_MYPY_CHECK_ID = re.compile(r"python\.component_[1-9][0-9]*\.mypy")
_AUDIT_RUFF_CHECK_ID = re.compile(r"python\.component_[1-9][0-9]*\.ruff")
_AUDIT_MYPY_LOCATION = re.compile(
	r"(?<![A-Za-z0-9_.-])quality_gate[\\/]"
	r"(?P<path>[A-Za-z0-9_.-]+(?:[\\/][A-Za-z0-9_.-]+)*\.py)"
	r":(?P<line>[1-9][0-9]{0,8})(?::[1-9][0-9]{0,8})?: error:"
)
_AUDIT_RUFF_LOCATION = re.compile(
	r"^\s*(?P<code>[A-Z][A-Z0-9]{1,7})\b[^\r\n]*\r?\n"
	r"\s*-->\s*(?P<root>quality_gate|tests|scripts)[\\/]"
	r"(?P<path>[A-Za-z0-9_.-]+(?:[\\/][A-Za-z0-9_.-]+)*\.py)"
	r":(?P<line>[1-9][0-9]{0,8}):[1-9][0-9]{0,8}\b",
	re.MULTILINE,
)
_AUDIT_MYPY_ERROR_CODE = re.compile(r"\berror:[^\r\n]*\[(?P<code>[a-z][a-z0-9-]{1,31})\]")
_AUDIT_MYPY_EXCEPTION_TYPE = re.compile(
	r"^(?P<type>(?:[A-Za-z_][A-Za-z0-9_]*\.)*"
	r"[A-Za-z_][A-Za-z0-9_]*(?:Error|Exception|Interrupt|Exit|StopIteration))(?::|$)"
)
_AUDIT_MYPY_COMMAND = re.compile(r"(?:^|\s)-m\s+mypy(?:\s|$)", re.IGNORECASE)
_AUDIT_MYPY_CATEGORY_PATTERNS = (
	("timeout", re.compile(r"timed out")),
	("tool-crash", re.compile(r"internal error|traceback\s+\(most recent call last\)\s*:")),
	(
		"cache-error",
		re.compile(
			r"\b(?:error(?:\s+(?:when|while))?|failed|unable(?:\s+to)?|cannot|could not)\s+"
			r"(?:to\s+)?(?:read(?:ing)?|writ(?:e|ing)|load(?:ing)?|sav(?:e|ing)|"
			r"creat(?:e|ing)|open(?:ing)?|updat(?:e|ing)|access(?:ing)?)\s+"
			r"(?:the\s+)?(?:mypy\s+)?cache\b"
			r"|\b(?:mypy\s+)?cache(?:\s+file|\s+directory)?\s+(?:is\s+)?"
			r"(?:corrupt|invalid|unavailable|not writable)\b"
		),
	),
	("invalid-invocation", re.compile(r"unrecognized arguments|invalid option")),
	("no-source-files", re.compile(r"no source files")),
	(
		"missing-module",
		re.compile(r"no module named|cannot find implementation|cannot find library stub"),
	),
	("bad-config", re.compile(r"config file|configuration error")),
)
_AUDIT_STATIC_LOCATION_RECORD = re.compile(
	r"(?:quality_gate|tests|scripts)/(?:[A-Za-z0-9_-][A-Za-z0-9_.-]*/)*"
	r"[A-Za-z0-9_-][A-Za-z0-9_.-]*\.py:[1-9][0-9]{0,8}"
)
_AUDIT_STATIC_SOURCE_FILE = re.compile(
	r"(?<![A-Za-z0-9_.-])quality_gate[\\/]"
	r"[A-Za-z0-9_.-]+(?:[\\/][A-Za-z0-9_.-]+)*\.py\b",
	re.IGNORECASE,
)
_AUDIT_STATIC_TRACEBACK_FRAME = re.compile(
	r'^\s*File "(?P<path>[^"\r\n]{1,1024})", line '
	r"(?P<line>[1-9][0-9]{0,8}), in (?P<function>[A-Za-z_][A-Za-z0-9_]{0,63}|<module>)\s*$"
)
_AUDIT_STATIC_TRACEBACK_FILE_LINE = re.compile(r"^\s*File\b")
_AUDIT_ANSI_ESCAPE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_AUDIT_STATIC_FRAME_FILE = re.compile(r"[A-Za-z0-9_.-]{1,128}")
_AUDIT_STATIC_FRAME_RECORD = re.compile(
	r"[A-Za-z0-9_.-]{1,128}:(?:[A-Za-z_][A-Za-z0-9_]{0,63}|<module>):[1-9][0-9]{0,8}"
)


def _static_line(value: object) -> int | None:
	if (
		isinstance(value, int)
		and not isinstance(value, bool)
		and 0 < value <= MAX_AUDIT_STATIC_LINE
	):
		return value
	return None


def _static_location(path: object, line: object) -> str | None:
	if not isinstance(path, str) or len(path) > MAX_AUDIT_STATIC_PATH_LENGTH:
		return None
	safe_line = _static_line(line)
	if safe_line is None:
		return None
	parts = path.replace("\\", "/").split("/")
	try:
		root_index = len(parts) - 1 - parts[::-1].index("quality_gate")
	except ValueError:
		return None
	relative_parts = parts[root_index + 1 :]
	if (
		not relative_parts
		or any(
			part in {"", ".", ".."} or re.fullmatch(r"[A-Za-z0-9_.-]+", part) is None
			for part in relative_parts
		)
		or not relative_parts[-1].endswith(".py")
	):
		return None
	return f"quality_gate/{'/'.join(relative_parts)}:{safe_line}"


def _static_check_patterns(
	check_id: str,
) -> tuple[re.Pattern[str], re.Pattern[str] | None] | None:
	if _AUDIT_MYPY_CHECK_ID.fullmatch(check_id) is not None:
		return _AUDIT_MYPY_LOCATION, _AUDIT_MYPY_ERROR_CODE
	if _AUDIT_RUFF_CHECK_ID.fullmatch(check_id) is not None:
		return _AUDIT_RUFF_LOCATION, None
	return None


def _static_finding_fields(finding: object) -> tuple[object, object, object]:
	if isinstance(finding, dict):
		return finding.get("path"), finding.get("line"), finding.get("message")
	return (
		getattr(finding, "path", None),
		getattr(finding, "line", None),
		getattr(finding, "message", None),
	)


def _mypy_diagnostic_output(check_id: str, message: str) -> str:
	"""Remove the runner's argv prefix before classifying tool output."""
	if _AUDIT_MYPY_CHECK_ID.fullmatch(check_id) is None:
		return message
	command, separator, output = message.partition("\n\n")
	return output if separator and _AUDIT_MYPY_COMMAND.search(command) is not None else message


def _static_message_details(
	message: str,
	location_pattern: re.Pattern[str],
	code_pattern: re.Pattern[str] | None,
) -> tuple[set[str], set[str]]:
	locations: set[str] = set()
	codes: set[str] = set()
	for match in location_pattern.finditer(message):
		parts = match.group("path").replace("\\", "/").split("/")
		if any(part in {"", ".", ".."} for part in parts):
			continue
		root = match.groupdict().get("root") or "quality_gate"
		location = f"{root}/{'/'.join(parts)}:{match.group('line')}"
		if len(location) <= MAX_AUDIT_STATIC_LOCATION_LENGTH:
			locations.add(location)
		code = match.groupdict().get("code")
		if code is not None:
			codes.add(code)
		if len(locations) >= MAX_AUDIT_STATIC_DETAILS:
			break
	if code_pattern is not None:
		codes.update(match.group("code") for match in code_pattern.finditer(message))
	return locations, codes


def _static_finding_details(findings: object, check_id: str) -> tuple[list[str], list[str]]:
	patterns = _static_check_patterns(check_id)
	if not isinstance(findings, (tuple, list)) or patterns is None:
		return [], []
	location_pattern, code_pattern = patterns
	locations: set[str] = set()
	codes: set[str] = set()
	for finding in findings:
		path, line, message = _static_finding_fields(finding)
		structured_location = _static_location(path, line)
		if structured_location is not None:
			locations.add(structured_location)
		if len(locations) >= MAX_AUDIT_STATIC_DETAILS:
			break
		if not isinstance(message, str):
			continue
		message = _mypy_diagnostic_output(check_id, message)
		message_locations, message_codes = _static_message_details(
			message, location_pattern, code_pattern
		)
		locations.update(message_locations)
		codes.update(message_codes)
		if len(locations) >= MAX_AUDIT_STATIC_DETAILS:
			break
	return sorted(locations)[:MAX_AUDIT_STATIC_DETAILS], sorted(codes)[:MAX_AUDIT_STATIC_DETAILS]


def _static_message_markers(message: str) -> set[str]:
	normalized_message = _AUDIT_ANSI_ESCAPE.sub("", message)
	lower_message = normalized_message.casefold()
	markers: set[str] = set()
	if _AUDIT_STATIC_SOURCE_FILE.search(normalized_message) is not None:
		markers.add("source-file")
	if "error:" in lower_message:
		markers.add("error-marker")
	if "command exited with " in lower_message:
		markers.add("empty-output")
	if "[output truncated]" in lower_message:
		markers.add("output-truncated")
	if "--show-traceback" in lower_message:
		markers.add("traceback-hint")
	if re.search(r"traceback\s+\(most recent call last\)\s*:", lower_message):
		markers.add("traceback-header")
	return markers


def _has_unparsed_mypy_traceback_frame(check_id: str, message: str) -> bool:
	if _AUDIT_MYPY_CHECK_ID.fullmatch(check_id) is None:
		return False
	return any(
		_AUDIT_STATIC_TRACEBACK_FILE_LINE.match(line)
		and _AUDIT_STATIC_TRACEBACK_FRAME.fullmatch(line) is None
		for line in message.splitlines()
	)


def _static_finding_markers(findings: object, check_id: str) -> list[str]:
	if not isinstance(findings, (tuple, list)):
		return ["no-message"]
	has_message = False
	markers: set[str] = set()
	for finding in findings:
		_, _, message = _static_finding_fields(finding)
		if not isinstance(message, str) or not message:
			continue
		has_message = True
		normalized_message = _AUDIT_ANSI_ESCAPE.sub("", _mypy_diagnostic_output(check_id, message))
		markers.update(_static_message_markers(normalized_message))
		if _has_unparsed_mypy_traceback_frame(check_id, normalized_message):
			markers.add("traceback-unparsed-frame")
	if not markers:
		markers.add("unclassified" if has_message else "no-message")
	return sorted(markers)


def _mypy_failure_category(findings: object) -> str:
	if not isinstance(findings, (tuple, list)):
		return "no-message"
	messages = [
		_mypy_diagnostic_output("python.component_1.mypy", message)
		for _, _, message in (_static_finding_fields(finding) for finding in findings)
		if isinstance(message, str) and message
	]
	if not messages:
		return "no-message"
	text = "\n".join(messages).casefold()
	for category, pattern in _AUDIT_MYPY_CATEGORY_PATTERNS:
		if pattern.search(text) is not None:
			return category
	if _AUDIT_STATIC_SOURCE_FILE.search(text) is not None and "error:" in text:
		return "source-error"
	return "other-error"


def _mypy_traceback_frames(findings: object) -> list[str]:
	if not isinstance(findings, (tuple, list)):
		return []
	frames: list[str] = []
	for finding in findings:
		_, _, message = _static_finding_fields(finding)
		if not isinstance(message, str):
			continue
		normalized_message = _AUDIT_ANSI_ESCAPE.sub(
			"", _mypy_diagnostic_output("python.component_1.mypy", message)
		)
		for line in normalized_message.splitlines():
			match = _AUDIT_STATIC_TRACEBACK_FRAME.fullmatch(line)
			if match is None:
				continue
			filename = match.group("path").replace("\\", "/").rsplit("/", 1)[-1]
			if _AUDIT_STATIC_FRAME_FILE.fullmatch(filename) is None:
				continue
			frame = f"{filename}:{match.group('function')}:{match.group('line')}"
			if frame not in frames:
				frames.append(frame)
			if len(frames) >= MAX_AUDIT_STATIC_FRAMES:
				return frames
	return frames


def _mypy_traceback_exception_type(findings: object) -> str | None:
	if not isinstance(findings, (tuple, list)):
		return None
	for finding in findings:
		_, _, message = _static_finding_fields(finding)
		if not isinstance(message, str):
			continue
		normalized_message = _AUDIT_ANSI_ESCAPE.sub(
			"", _mypy_diagnostic_output("python.component_1.mypy", message)
		)
		in_traceback = False
		for line in normalized_message.splitlines():
			if re.search(r"traceback\s+\(most recent call last\)\s*:", line, re.IGNORECASE):
				in_traceback = True
				continue
			if not in_traceback:
				continue
			traceback_line = line.strip().removeprefix("|").strip()
			match = _AUDIT_MYPY_EXCEPTION_TYPE.match(traceback_line)
			if match is not None:
				return match.group("type").rsplit(".", 1)[-1]
	return None


def static_check_record(check_id: str, findings: object) -> dict[str, Any]:
	"""Return only bounded path, code, and fixed category data for static failures."""
	if _static_check_patterns(check_id) is None:
		return {}
	locations, codes = _static_finding_details(findings, check_id)
	record: dict[str, Any] = {"markers": _static_finding_markers(findings, check_id)}
	if locations:
		record["locations"] = locations
	if codes:
		record["codes"] = codes
	if _AUDIT_MYPY_CHECK_ID.fullmatch(check_id) is not None:
		record["category"] = _mypy_failure_category(findings)
		exception_type = _mypy_traceback_exception_type(findings)
		if exception_type is not None:
			record["exception_type"] = exception_type
		frames = _mypy_traceback_frames(findings)
		if frames:
			record["frames"] = frames
	return record


def _append_static_locations(check: dict[str, Any], line: str) -> str:
	locations = check.get("locations")
	if isinstance(locations, list):
		safe_locations = sorted(
			{
				location
				for location in locations
				if isinstance(location, str)
				and len(location) <= MAX_AUDIT_STATIC_LOCATION_LENGTH
				and _AUDIT_STATIC_LOCATION_RECORD.fullmatch(location) is not None
			}
		)[:MAX_AUDIT_STATIC_DETAILS]
		if safe_locations:
			line += f" locations={', '.join(safe_locations)}"
	return line


def _append_static_codes(check_id: str, check: dict[str, Any], line: str) -> str:
	codes = check.get("codes")
	if isinstance(codes, list):
		code_pattern = (
			re.compile(r"[a-z][a-z0-9-]{1,31}")
			if _AUDIT_MYPY_CHECK_ID.fullmatch(check_id) is not None
			else re.compile(r"[A-Z][A-Z0-9]{1,7}")
		)
		safe_codes = sorted(
			{code for code in codes if isinstance(code, str) and code_pattern.fullmatch(code)}
		)[:MAX_AUDIT_STATIC_DETAILS]
		if safe_codes:
			line += f" codes={', '.join(safe_codes)}"
	return line


def _append_static_markers(check: dict[str, Any], line: str) -> str:
	markers = check.get("markers")
	if isinstance(markers, list):
		safe_markers = sorted(
			{
				marker
				for marker in markers
				if isinstance(marker, str) and marker in _AUDIT_STATIC_MARKERS
			}
		)
		if safe_markers:
			line += f" markers={','.join(safe_markers)}"
	return line


def _append_mypy_details(check: dict[str, Any], line: str) -> str:
	category = check.get("category")
	if isinstance(category, str) and category in _AUDIT_MYPY_CATEGORIES:
		line += f" category={category}"
	exception_type = check.get("exception_type")
	if (
		isinstance(exception_type, str)
		and _AUDIT_MYPY_EXCEPTION_TYPE.fullmatch(exception_type) is not None
	):
		line += f" exception={exception_type}"
	frames = check.get("frames")
	if isinstance(frames, list):
		safe_frames = [
			frame
			for frame in frames
			if isinstance(frame, str) and _AUDIT_STATIC_FRAME_RECORD.fullmatch(frame) is not None
		][:MAX_AUDIT_STATIC_FRAMES]
		if safe_frames:
			line += f" frames={', '.join(safe_frames)}"
	return line


def static_check_diagnostic_line(check_id: str, check: dict[str, Any], line: str) -> str:
	"""Append validated static-check details to one human-readable audit line."""
	if _static_check_patterns(check_id) is None:
		return line
	line = _append_static_locations(check, line)
	line = _append_static_codes(check_id, check, line)
	line = _append_static_markers(check, line)
	if _AUDIT_MYPY_CHECK_ID.fullmatch(check_id) is not None:
		line = _append_mypy_details(check, line)
	return line
