"""quality background findings."""

from __future__ import annotations

import json
from typing import Any

from . import quality_background_state as state
from .quality_background_common import FILE_FINDING_CHECKS


def _prior_signatures(
	previous: dict[str, Any] | None, audiences: list[str]
) -> dict[str, dict[str, Any]]:
	if previous is None:
		return {}
	result: dict[str, dict[str, Any]] = {}
	for audience in audiences:
		clean = _finding_state(previous.get("last_findings", {}).get(audience))
		if clean:
			result[audience] = clean
	return result


def _finding_state(value: object) -> dict[str, Any]:
	if isinstance(value, str):
		return {"types": [value]}
	if not isinstance(value, dict):
		return {}
	result: dict[str, Any] = {}
	for check, signatures in value.items():
		if check == "types":
			clean = _signature_list(signatures)
			if clean:
				result[check] = clean
		elif check in FILE_FINDING_CHECKS:
			paths = _path_signatures(signatures)
			if paths:
				result[check] = paths
	return result


def _signature_list(value: object) -> list[str]:
	if isinstance(value, str):
		return [value]
	if isinstance(value, list) and all(isinstance(item, str) for item in value):
		return value
	return []


def _path_signatures(value: object) -> dict[str, list[str]]:
	if not isinstance(value, dict):
		return {}
	result = {}
	for path, signatures in value.items():
		if not isinstance(path, str):
			continue
		clean = _signature_list(signatures)
		if clean:
			result[path] = clean
	return result


def _finding_key(check: str, finding: object) -> str:
	return state.key(
		json.dumps({"check": check, "finding": finding}, sort_keys=True, ensure_ascii=True)
	)


def _ruff_finding_identities(report: dict[str, Any]) -> list[object]:
	identities: list[object] = []
	for item in report.get("files", []):
		if not isinstance(item, dict) or item.get("status") != "failed":
			continue
		path = item.get("path")
		if item.get("format") == "failed":
			identities.append({"path": path, "kind": "format"})
		identities.extend(
			{"path": path, "kind": "lint", "finding": finding}
			for finding in item.get("findings", [])
			if isinstance(finding, dict)
		)
	return identities


def _secret_finding_identities(report: dict[str, Any]) -> list[object]:
	return [
		{"path": item.get("path"), "kind": "secret", "finding": finding}
		for item in report.get("files", [])
		if isinstance(item, dict)
		for finding in item.get("findings", [])
		if isinstance(finding, dict) and finding.get("status") == "failed"
	]


def _finding_signature(
	check: str, report: dict[str, Any], input_paths: list[str] | None = None
) -> dict[str, list[str]] | list[str] | None:
	if check in FILE_FINDING_CHECKS:
		paths = set(input_paths or [])
		paths.update(
			item["path"]
			for item in report.get("files", [])
			if isinstance(item, dict) and isinstance(item.get("path"), str)
		)
		findings_by_path: dict[str, list[str]] = {path: [] for path in paths}
		if report.get("status") == "failed":
			for finding in _reader_finding_identities(check, report):
				path = finding.get("path") if isinstance(finding, dict) else None
				if isinstance(path, str):
					findings_by_path.setdefault(path, []).append(_finding_key(check, finding))
		return {path: sorted(set(values)) for path, values in findings_by_path.items()}
	if report.get("status") != "failed":
		return None
	# Preserve the existing aggregate behavior for the shared Types check.
	return [_finding_key(check, {"findings": report.get("findings", [])})]


def _reader_finding_identities(check: str, report: dict[str, Any]) -> list[object]:
	if check == "ruff":
		return _ruff_finding_identities(report)
	if check == "secrets":
		return _secret_finding_identities(report)
	return [item for item in report.get("files", []) if isinstance(item, dict)]


def _new_ruff_file(
	item: dict[str, Any], new_signatures: dict[str, set[str]]
) -> dict[str, Any] | None:
	path = item.get("path")
	path_signatures = new_signatures.get(path, set()) if isinstance(path, str) else set()
	findings = []
	for finding in item.get("findings", []):
		if not isinstance(finding, dict):
			continue
		identity = {"path": path, "kind": "lint", "finding": finding}
		if _finding_key("ruff", identity) in path_signatures:
			findings.append(finding)
	new_format = (
		item.get("format") == "failed"
		and _finding_key("ruff", {"path": path, "kind": "format"}) in path_signatures
	)
	if not findings and not new_format:
		return None
	filtered = dict(item)
	filtered["findings"] = findings
	if not new_format and filtered.get("format") == "failed":
		filtered.pop("format")
	return filtered


def _new_ruff_report(report: dict[str, Any], new_signatures: dict[str, set[str]]) -> dict[str, Any]:
	visible = dict(report)
	visible["files"] = [
		filtered
		for item in report.get("files", [])
		if isinstance(item, dict)
		if (filtered := _new_ruff_file(item, new_signatures)) is not None
	]
	return visible


def _new_secret_file(
	item: dict[str, Any], new_signatures: dict[str, set[str]]
) -> dict[str, Any] | None:
	path = item.get("path")
	path_signatures = new_signatures.get(path, set()) if isinstance(path, str) else set()
	findings = []
	for finding in item.get("findings", []):
		if not isinstance(finding, dict) or finding.get("status") != "failed":
			continue
		identity = {"path": path, "kind": "secret", "finding": finding}
		if _finding_key("secrets", identity) in path_signatures:
			findings.append(finding)
	if not findings:
		return None
	filtered = dict(item)
	filtered["findings"] = findings
	return filtered


def _new_secret_report(
	report: dict[str, Any], new_signatures: dict[str, set[str]]
) -> dict[str, Any]:
	visible = dict(report)
	visible["files"] = [
		filtered
		for item in report.get("files", [])
		if isinstance(item, dict)
		if (filtered := _new_secret_file(item, new_signatures)) is not None
	]
	return visible


def _new_builtin_report(
	report: dict[str, Any], new_signatures: dict[str, set[str]]
) -> dict[str, Any]:
	visible = dict(report)
	visible["files"] = [
		item
		for item in report.get("files", [])
		if isinstance(item, dict)
		and _finding_key(report["check"], item) in new_signatures.get(item.get("path", ""), set())
	]
	return visible


def _new_findings_report(
	check: str, report: dict[str, Any], new_signatures: dict[str, set[str]]
) -> dict[str, Any]:
	if check == "ruff":
		return _new_ruff_report(report, new_signatures)
	if check == "secrets":
		return _new_secret_report(report, new_signatures)
	if check in {"builtin_secrets", "legacy_security"}:
		return _new_builtin_report(report, new_signatures)
	return dict(report)


def _visible_report(
	report: dict[str, Any],
	signature: dict[str, list[str]] | list[str] | None,
	previous: object,
	include_clean: bool,
) -> dict[str, Any] | None:
	name = report["check"]
	prior = _signature_list(previous)
	repeated = isinstance(signature, list) and signature == prior
	if report["status"] == "failed" and not include_clean:
		if name in FILE_FINDING_CHECKS:
			if not isinstance(signature, dict):
				return report
			previous_by_path = _path_signatures(previous)
			new_signatures = {
				path: set(current) - set(previous_by_path.get(path, []))
				for path, current in signature.items()
			}
			new_signatures = {path: values for path, values in new_signatures.items() if values}
			if not new_signatures:
				return None
			return _new_findings_report(name, report, new_signatures)
		if repeated and name == "types":
			return {
				"check": "types",
				"status": "failed",
				"reason": "repeated_findings",
				"findings": [],
			}
		if repeated:
			return None
	if report["status"] in {"passed", "not_applicable"} and not include_clean:
		return None
	return report
