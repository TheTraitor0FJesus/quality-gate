"""quality feedback lines."""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import Any

from _shared.quality_diagnostics import record
from _shared.quality_events import MAX_FILES
from _shared.quality_legacy_security import MAX_BUILTIN_FINDINGS

from .quality_feedback_common import (
	CHECKS,
	FINGERPRINT,
	FIRST_CONTROL_CODE,
	MAX_INTEGRITY_FINDINGS,
	MAX_PATH_CHARS,
	MAX_SECRET_FINDINGS,
	MAX_TYPE_FINDINGS,
	MYPY_RULE,
	RECOVERY,
	RULE,
)


def safe_relative(value: object) -> str | None:
	if not isinstance(value, str) or not value or len(value) > MAX_PATH_CHARS:
		return None
	if any(ord(character) < FIRST_CONTROL_CODE for character in value):
		return None
	path = PurePosixPath(value.replace("\\", "/"))
	if path.is_absolute() or ".." in path.parts or ":" in value:
		return None
	return path.as_posix()


def ruff_lines(files: object) -> list[str]:
	if not isinstance(files, list):
		return []
	lines = []
	for item in files[:10]:
		if not isinstance(item, dict) or (path := safe_relative(item.get("path"))) is None:
			continue
		findings = item.get("findings", [])
		if not isinstance(findings, list):
			continue
		for finding in findings[:200]:
			if not isinstance(finding, dict):
				continue
			rule, line, column = finding.get("rule"), finding.get("line"), finding.get("column")
			if not isinstance(rule, str) or not RULE.fullmatch(rule):
				continue
			if type(line) is not int or type(column) is not int or min(line, column) <= 0:
				continue
			lines.append(
				f"{path}:{line}:{column} Ruff {rule}: violation remains; "
				"resolve this rule in the final file."
			)
		if item.get("format") == "failed":
			lines.append(f"{path}: Ruff format check failed; correct formatting in the final file.")
	return lines


def integrity_lines(findings: object) -> list[str]:
	"""Render only Gate locations; never echo marker text or provider messages."""
	if not isinstance(findings, list):
		return []
	lines = []
	for finding in findings[:MAX_INTEGRITY_FINDINGS]:
		if not isinstance(finding, dict):
			continue
		path = safe_relative(finding.get("path"))
		line = finding.get("line")
		if path is None or type(line) is not int or not 0 < line <= 2**31 - 1:
			continue
		lines.append(
			f"{path}:{line} repository.git.conflict_markers: "
			"resolve the merge conflict in the final file."
		)
	return lines


def typing_lines(findings: object) -> list[str]:
	"""Keep mypy locations and rule identities without echoing source or messages."""
	if not isinstance(findings, list) or len(findings) > MAX_TYPE_FINDINGS:
		return []
	lines = []
	for finding in findings:
		if not isinstance(finding, dict):
			return []
		path = safe_relative(finding.get("path"))
		line, column, rule = finding.get("line"), finding.get("column"), finding.get("rule")
		if (
			path in {None, "."}
			or type(line) is not int
			or type(column) is not int
			or not 0 < line <= 2**31 - 1
			or not 0 < column <= 2**31 - 1
			or not isinstance(rule, str)
			or MYPY_RULE.fullmatch(rule) is None
		):
			return []
		lines.append(
			f"{path}:{line}:{column} mypy {rule}: type error remains; "
			"resolve this rule in the analyzed component."
		)
	return list(dict.fromkeys(lines))


def builtin_lines(files: list[dict[str, Any]]) -> list[str]:
	lines = []
	for item in files[:MAX_BUILTIN_FINDINGS]:
		path = safe_relative(item.get("path")) if isinstance(item, dict) else None
		if path is None:
			continue
		line = item.get("line")
		if type(line) is int and 0 < line <= 2**31 - 1:
			lines.append(
				f"{path}:{line} secrets.builtin: preserved built-in protection found "
				"a possible secret; remove it. "
				"Gate waivers apply only to secrets.candidate."
			)
	return lines


def security_lines(report: dict[str, Any]) -> list[str]:
	if report["check"] == "builtin_secrets":
		return builtin_lines(report.get("files", [])) or [
			"Built-in protection FAILED: restore valid finding locations and repeat verification."
		]
	lines = [
		"Existing security protection found a possible secret; remove it from the touched content."
	]
	for item in report.get("files", [])[:MAX_FILES]:
		if isinstance(item, dict) and (path := safe_relative(item.get("path"))) is not None:
			lines.append(
				f"{path}: legacy security finding; inspect locally without echoing the value."
			)
	return lines


def unchecked_scope(report: dict[str, Any]) -> list[str]:
	"""Show host-owned input scope without treating it as the exact failing path."""
	lines = []
	root = report.get("root")
	if (
		isinstance(root, str)
		and len(root) <= MAX_PATH_CHARS
		and not any(ord(character) < FIRST_CONTROL_CODE for character in root)
		and Path(root).is_absolute()
	):
		lines.append(f"Repository: {root}")
	paths = report.get("input_paths")
	if isinstance(paths, list):
		for value in paths[:MAX_FILES]:
			if (path := safe_relative(value)) is not None:
				lines.append(f"Input path: {path}")
	return lines


def unchecked_lines(report: dict[str, Any], check: str) -> list[str]:
	lines: list[str] = []
	clean = record(report)
	reason = report.get("reason")
	action = (
		RECOVERY.get(
			reason,
			"Restore hook prerequisites and repeat the edit; verification remains incomplete.",
		)
		if isinstance(reason, str)
		else ("Restore hook prerequisites and repeat the edit; verification remains incomplete.")
	)
	code = reason if isinstance(reason, str) and reason in RECOVERY else "unknown"
	if reason == "deadline" and (
		check == "background" or clean["diagnostic"].get("phase") == "background"
	):
		action = (
			"Inspect the background work, drain and cleanup deadline; "
			"the foreground edit budget does not establish the cause. Retry current bytes."
		)
	lines.append(f"{check} UNCHECKED: {action} [reason={code}]")
	details = clean["diagnostic"]
	lines.append(
		"Diagnostic: "
		+ " ".join(
			f"{name}={details.get(name, 'unavailable')}"
			for name in (
				"operation",
				"phase",
				"category",
				"errno",
				"winerror",
				"limit_dimension",
				"observed",
				"allowed",
			)
		)
	)
	lines.append(
		"Call: "
		+ " ".join(
			f"{name}={clean.get('event', {}).get(name, 'unavailable')}"
			for name in ("session_id", "turn_id", "tool_use_id")
		)
	)
	lines.append(
		"Missing evidence: complete current verification; "
		"unavailable diagnostic fields are not established causes."
	)
	if clean.get("writes_may_have_occurred") is True:
		lines.append(
			"Partial writes may have occurred; inspect final bytes before retrying verification."
		)
	elif clean.get("writes_may_have_occurred") is False:
		lines.append("Writes from this check: none.")
	else:
		lines.append("Writes from this check: unavailable.")
	lines.extend(unchecked_scope(clean))
	if "root" not in clean:
		lines.append("Repository: unavailable")
	if not clean.get("input_paths"):
		lines.append("Input scope: unavailable")
	lines.append(f"Background event: {clean.get('background_event_id', 'unavailable')}")
	return lines


def report_lines(reports: list[dict[str, Any]]) -> tuple[list[str], bool]:
	lines: list[str] = []
	security_block = False
	for report in reports:
		raw_check = report.get("check")
		check = raw_check if isinstance(raw_check, str) and raw_check in CHECKS else "quality"
		status = report.get("status")
		if status in {"passed", "not_applicable", "pending"}:
			continue
		if check in {"integrity", "secrets"} and status == "waived":
			continue
		if status == "failed" and check == "ruff":
			lines.extend(
				ruff_lines(report.get("files"))
				or ["Ruff FAILED: resolve final lint/format findings."]
			)
		elif status == "failed" and check == "secrets":
			lines.extend(secret_lines(report.get("files")))
		elif status == "failed" and check == "integrity":
			lines.extend(
				integrity_lines(report.get("findings"))
				or ["Integrity FAILED: resolve the merge conflict."]
			)
		elif status == "failed" and check == "types":
			if report.get("reason") == "repeated_findings":
				lines.append("types FAILED: unchanged findings remain; resolve them.")
			else:
				lines.extend(
					typing_lines(report.get("findings"))
					or ["types UNCHECKED: restore valid mypy locations and repeat verification."]
				)
		elif status == "failed" and check in {"legacy_security", "builtin_secrets"}:
			security_block = True
			lines.extend(security_lines(report))
		else:
			lines.extend(unchecked_lines(report, check))
	return lines, security_block


def secret_finding_line(finding: object, path: str) -> str | None:
	if not isinstance(finding, dict) or finding.get("check_id") != "secrets.candidate":
		raise ValueError("invalid_secret_finding")
	line, fingerprint = finding.get("line"), finding.get("fingerprint")
	if (
		type(line) is not int
		or not 0 < line <= 2**31 - 1
		or not isinstance(fingerprint, str)
		or not FINGERPRINT.fullmatch(fingerprint)
	):
		raise ValueError("invalid_secret_finding")
	status = finding.get("status", "failed")
	if not isinstance(status, str) or status not in {"failed", "waived"}:
		raise ValueError("invalid_secret_finding")
	if status == "waived":
		return None
	return (
		f"{path}:{line} secrets.candidate: possible secret "
		f"(fingerprint: {fingerprint}); remove the value from touched content "
		"and rotate or revoke it if it is a real credential."
	)


def secret_lines(files: object) -> list[str]:
	"""Validate the complete presentation before emitting deduplicated diagnostics."""
	invalid = [
		"secrets UNCHECKED: Restore a valid source-free scanner report and repeat verification."
	]
	if not isinstance(files, list) or not 0 < len(files) <= MAX_FILES:
		return invalid
	lines = []
	total = 0
	try:
		for item in files:
			if not isinstance(item, dict) or (path := safe_relative(item.get("path"))) is None:
				return invalid
			findings = item.get("findings")
			if not isinstance(findings, list):
				return invalid
			total += len(findings)
			if total > MAX_SECRET_FINDINGS:
				return invalid
			for finding in findings:
				if (text := secret_finding_line(finding, path)) is not None:
					lines.append(text)
	except ValueError:
		return invalid
	return list(dict.fromkeys(lines)) or invalid
