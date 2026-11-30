"""quality background validation."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from python_types.freshness import digest, file_identity, plain_path
from python_types.inputs import input_identities, snapshot_inputs
from python_types.results import REASONS as TYPE_REASONS
from python_types.results import STATUS_EXIT, unchecked, validate_result
from python_types.selections import gate_cache_root, release_inventory

from . import quality_background_state as state
from .quality_background_release import _release_bound
from .quality_diagnostics import record, safe_diagnostic


def check_enabled(settings: dict[str, Any], name: str) -> bool:
	from .quality_legacy_security import heavy_security_enabled

	return name in settings["enabled"] or (
		name == "legacy_security"
		and "secrets" not in settings["enabled"]
		and heavy_security_enabled()
	)


def selected_checks(settings: dict[str, Any], checks: object) -> list[str]:
	if checks is None:
		return ["types"] if "types" in settings["enabled"] else []
	if (
		not isinstance(checks, list)
		or not checks
		or any(not isinstance(name, str) or name not in state.BACKGROUND_CHECKS for name in checks)
		or len(set(checks)) != len(checks)
		or any(not check_enabled(settings, name) for name in checks)
	):
		raise ValueError("invalid_checks")
	return [name for name in state.BACKGROUND_CHECK_ORDER if name in checks]


def current_inputs(root: Path, paths: list[str], deadline: float) -> list[dict[str, Any]]:
	files = []
	for name in sorted(paths):
		path = root / name
		plain_path(path)
		sha256 = file_identity(path, deadline, 128 * 1024)[0] if path.exists() else None
		files.append({"path": name, "sha256": sha256})
	return snapshot_inputs(root, files, deadline)


def _fresh_inputs(request: dict[str, Any], deadline: float) -> None:
	root = Path(request["root"])
	paths = [item["path"] for item in request["files"]]
	current = current_inputs(root, paths, deadline)
	if input_identities(current) != input_identities(request["files"]):
		raise ValueError("stale_result")


def _fresh_validation_inputs(
	check: str, report: dict[str, Any], request: dict[str, Any], deadline: float
) -> None:
	inputs = report.get("inputs")
	if inputs is None:
		if report.get("status") in {"passed", "failed", "waived"}:
			raise ValueError("invalid_provider_result")
		return
	root = Path(request["root"])
	if check == "ruff":
		from python_quality.check import validated_inputs

		current = validated_inputs(inputs, root, deadline)
	elif check == "secrets":
		from secret_scan.results import configuration_inputs

		current = configuration_inputs(inputs, root, deadline)
	else:
		return
	if current != inputs:
		raise ValueError("stale_result")


def _validation_error_reason(
	error: OSError | ValueError | TypeError | KeyError | RuntimeError,
) -> str:
	if isinstance(error, OSError):
		return "stale_result" if isinstance(error, FileNotFoundError) else "io"
	reason = str(error)
	if reason not in {
		"cancelled",
		"deadline",
		"invalid_provider_result",
		"io",
		"limits",
		"stale_input",
		"stale_result",
		"unsafe_path",
	}:
		return "stale_result"
	return reason


def _fresh_completed_report(
	check: str, report: dict[str, Any], request: dict[str, Any], deadline: float
) -> dict[str, Any]:
	if report.get("status") not in {"passed", "failed", "not_applicable", "waived"}:
		return report
	try:
		_fresh_inputs(request, deadline)
		_fresh_validation_inputs(check, report, request, deadline)
	except (OSError, ValueError, TypeError, KeyError, RuntimeError) as error:
		return {
			"check": check,
			"status": "unchecked",
			"reason": _validation_error_reason(error),
		}
	return report


def _validate_builtin(report: object, request: dict[str, Any], deadline: float) -> dict[str, Any]:
	from .quality_legacy_security import MAX_BUILTIN_FINDINGS

	if (
		not isinstance(report, dict)
		or report.get("check") != "builtin_secrets"
		or set(report) not in ({"check", "status", "files"}, {"check", "status", "reason", "files"})
	):
		return {
			"check": "builtin_secrets",
			"status": "unchecked",
			"reason": "invalid_provider_result",
		}
	if report.get("status") == "unchecked":
		if report.get("reason") == "security_unavailable":
			return {
				"check": "builtin_secrets",
				"status": "unchecked",
				"reason": "security_unavailable",
			}
		return {
			"check": "builtin_secrets",
			"status": "unchecked",
			"reason": "invalid_provider_result",
		}
	try:
		_fresh_inputs(request, deadline)
		expected = {item["path"] for item in request["files"] if item["sha256"] is not None}
		files = report.get("files")
		if (
			report.get("status") not in {"passed", "failed"}
			or not isinstance(files, list)
			or len(files) > MAX_BUILTIN_FINDINGS
			or any(
				not isinstance(item, dict)
				or set(item) != {"path", "line", "check_id"}
				or item.get("path") not in expected
				or type(item.get("line")) is not int
				or not 0 < item["line"] <= 2**31 - 1
				or item.get("check_id") != "secrets.builtin"
				for item in files
			)
			or (report["status"] == "failed") != bool(files)
		):
			raise ValueError("invalid_provider_result")
		require_unique = {(item["path"], item["line"]) for item in files}
		if len(require_unique) != len(files):
			raise ValueError("invalid_provider_result")
		return {"check": "builtin_secrets", "status": report["status"], "files": files}
	except (OSError, ValueError, TypeError, KeyError) as error:
		return {
			"check": "builtin_secrets",
			"status": "unchecked",
			"reason": _validation_error_reason(error),
		}


def _not_applicable(report: object, check: str, has_files: bool) -> dict[str, Any] | None:
	if not isinstance(report, dict) or report.get("status") != "not_applicable":
		return None
	valid = report.get("schema") == 1 and report.get("files") == []
	if check == "ruff":
		valid = (
			valid
			and set(report)
			== {"schema", "status", "reason", "files", "phase", "writes_may_have_occurred"}
			and not has_files
			and report.get("phase") == "validate"
			and report.get("writes_may_have_occurred") is False
			and report.get("reason") == "no_python_files"
		)
	else:
		valid = (
			valid
			and set(report)
			== {
				"schema",
				"check",
				"check_id",
				"status",
				"reason",
				"files",
				"selections",
				"inputs",
				"writes_may_have_occurred",
			}
			and not has_files
			and report.get("check") == "secrets"
			and report.get("check_id") == "secrets.candidate"
			and report.get("writes_may_have_occurred") is False
			and report.get("reason") == "no_files"
		)
	return {"check": check, "status": "not_applicable"} if valid else None


def _fresh_not_applicable(
	report: object,
	check: str,
	has_files: bool,
	request: dict[str, Any],
	deadline: float,
) -> dict[str, Any] | None:
	not_applicable = _not_applicable(report, check, has_files)
	if not_applicable is None:
		return None
	return _fresh_completed_report(check, not_applicable, request, deadline)


def _unchecked_reports(checks: list[str], reason: str, root: str) -> list[dict[str, Any]]:
	names = [*checks, *(["builtin_secrets"] if "secrets" in checks else [])]
	reports = []
	for name in names:
		if name == "types":
			report = unchecked(reason)
			report["root"] = root
			report["diagnostic"] = {"operation": "background_collect", "phase": "background"}
			reports.append(report)
		else:
			reports.append(
				{
					"check": name,
					"status": "unchecked",
					"reason": reason,
					"root": root,
					"phase": "validate",
					"writes_may_have_occurred": False,
					"diagnostic": {"operation": "background_collect", "phase": "background"},
				}
			)
	return reports


def _composite_reports(
	checks: list[str],
	wire: object,
	request: dict[str, Any],
	settings: dict[str, Any],
	deadline: float,
	inventory: dict[str, Any],
) -> list[dict[str, Any]]:
	root = request["root"]
	results = wire.get("results") if isinstance(wire, dict) and wire.get("schema") == 1 else None
	if not isinstance(results, dict):
		results = {"types": {"wire": wire}}
	release_inventories = {settings["provider_release"]: inventory}
	reports = []
	for name in checks:
		report = _validate_check(
			name, results.get(name), request, settings, deadline, release_inventories
		)
		report.update(check=name, root=root)
		reports.append(report)
		if name == "secrets":
			entry = results.get("builtin_secrets")
			builtin = _validate_builtin(
				entry.get("report") if isinstance(entry, dict) else None,
				request,
				deadline,
			)
			builtin["root"] = root
			reports.append(builtin)
	return reports


def _completed_reports(
	document: dict[str, Any], settings: dict[str, Any], deadline: float
) -> list[dict[str, Any]]:
	request = document["request"]
	checks = document.get("checks", ["types"])
	root = request["root"]
	if document["settings"] != settings:
		state.signal_cancel(Path(request["cancel_path"]))
		active_checks = [name for name in checks if check_enabled(settings, name)]
		return _unchecked_reports(active_checks, "settings_changed", root)
	if document["wire"] is None:
		failure = document["report"] or unchecked("background_unavailable")
		reports = _unchecked_reports(checks, failure.get("reason", "background_unavailable"), root)
		for report in reports:
			report["diagnostic"] = {
				**safe_diagnostic(failure.get("diagnostic")),
				**safe_diagnostic(
					{
						"operation": "background_worker",
						"phase": "background",
						"errno": document.get("failure_errno"),
						"winerror": document.get("failure_winerror"),
					}
				),
			}
			report["event"] = document.get("origin_event", {})
			report["background_event_id"] = request.get("event_id")
			report["input_paths"] = [
				item["path"]
				for item in request.get("inputs", [])
				if isinstance(item, dict) and "path" in item
			]
		return reports
	try:
		inventory = release_inventory(settings["provider_release"], request, deadline)
		if digest(inventory) != document.get("engine_identity"):
			return _unchecked_reports(checks, "release", root)
	except (OSError, ValueError, KeyError):
		return _unchecked_reports(checks, "release", root)
	return _composite_reports(checks, document["wire"], request, settings, deadline, inventory)


def _validate_check(
	name: str,
	entry: object,
	request: dict[str, Any],
	settings: dict[str, Any],
	deadline: float,
	release_inventories: dict[str, dict[str, Any]],
) -> dict[str, Any]:
	if not isinstance(entry, dict):
		return {"check": name, "status": "unchecked", "reason": "invalid_provider_result"}
	report, wire = entry.get("report"), entry.get("wire")
	if isinstance(report, dict) and report.get("status") == "unchecked" and "diagnostic" in report:
		clean = record({**report, "check": name})
		clean["writes_may_have_occurred"] = False
		return clean
	if name == "types":
		return _validate_types(report, wire, request, settings, deadline)
	if not isinstance(report, dict):
		return {"check": name, "status": "unchecked", "reason": "invalid_provider_result"}
	if name == "ruff":
		return _validate_ruff(report, request, settings, deadline, release_inventories)
	if name == "secrets":
		return _validate_secrets(report, request, settings, deadline, release_inventories)
	if name == "legacy_security":
		return _validate_legacy_security(report, request, deadline)
	return {"check": name, "status": "unchecked", "reason": "invalid_provider_result"}


def _validate_legacy_security(
	report: dict[str, Any], request: dict[str, Any], deadline: float
) -> dict[str, Any]:
	"""Accept only fresh, source-free heavy-scanner findings for requested files."""
	failure = {
		"check": "legacy_security",
		"status": "unchecked",
		"reason": "invalid_provider_result",
	}
	if report.get("check") != "legacy_security" or set(report) not in (
		{"check", "status", "files"},
		{"check", "status", "files", "reason"},
	):
		return failure
	if report.get("status") == "unchecked":
		if report.get("reason") == "security_unavailable" and report.get("files") == []:
			return {**failure, "reason": "security_unavailable"}
		return failure
	try:
		_fresh_inputs(request, deadline)
		expected = {item["path"] for item in request["files"] if item["sha256"] is not None}
		files = report.get("files")
		if (
			report.get("status") not in {"passed", "failed"}
			or not isinstance(files, list)
			or len(files) > len(expected)
			or any(
				not isinstance(item, dict)
				or set(item) != {"path"}
				or item.get("path") not in expected
				for item in files
			)
			or len({item["path"] for item in files}) != len(files)
			or (report["status"] == "failed") != bool(files)
		):
			return failure
		return {"check": "legacy_security", "status": report["status"], "files": files}
	except (OSError, ValueError, TypeError, KeyError) as error:
		return {**failure, "reason": _validation_error_reason(error)}


def _validate_types(
	report: object,
	wire: object,
	request: dict[str, Any],
	settings: dict[str, Any],
	deadline: float,
) -> dict[str, Any]:
	if wire is None:
		if (
			isinstance(report, dict)
			and set(report)
			== {
				"schema",
				"check",
				"status",
				"reason",
				"files",
				"findings",
				"selections",
				"writes_may_have_occurred",
			}
			and report.get("check") == "types"
			and report.get("status") == "unchecked"
			and report.get("reason") in TYPE_REASONS | {"stale_result"}
			and report.get("files") == []
			and report.get("findings") == []
			and report.get("selections") == []
			and report.get("writes_may_have_occurred") is False
		):
			return report
		return {"check": "types", "status": "unchecked", "reason": "invalid_provider_result"}
	return validate_result(
		json.dumps(wire),
		STATUS_EXIT.get(wire.get("status", ""), 2) if isinstance(wire, dict) else 2,
		request,
		settings["provider_release"],
		deadline,
	)


def _validate_ruff(
	report: dict[str, Any],
	request: dict[str, Any],
	settings: dict[str, Any],
	deadline: float,
	release_inventories: dict[str, dict[str, Any]],
) -> dict[str, Any]:
	from python_quality.check import REASONS as RUFF_REASONS
	from python_quality.check import STATUS_EXIT as RUFF_STATUS_EXIT
	from python_quality.check import unchecked as unchecked_ruff
	from python_quality.check import validate_result as validate_ruff

	reason = report.get("reason")
	if (
		report.get("status") == "unchecked"
		and isinstance(reason, str)
		and reason in RUFF_REASONS | {"stale_result"}
		and report == unchecked_ruff(reason, phase="validate")
	):
		return {"check": "ruff", "status": "unchecked", "reason": reason}
	files = [
		item
		for item in request["files"]
		if item["sha256"] is not None and Path(item["path"]).suffix.lower() in {".py", ".pyi"}
	]
	not_applicable = _fresh_not_applicable(report, "ruff", bool(files), request, deadline)
	if not_applicable is not None:
		return not_applicable
	validation_request = {
		"schema": 1,
		"root": request["root"],
		"files": files,
		"phase": "validate",
	}
	validated = validate_ruff(
		json.dumps(report),
		RUFF_STATUS_EXIT.get(report.get("status", ""), 2),
		validation_request,
		settings["provider_release"],
		phase="validate",
	)
	bound = _release_bound(validated, request, deadline, "ruff", release_inventories)
	if bound.get("reason") is not None:
		return bound
	try:
		for selection in bound.get("selections", []):
			python = Path(selection["python"])
			if not _ruff_python_path_is_current(selection, python, request, settings):
				return {"status": "unchecked", "reason": "runtime"}
			plain_path(python.parent)
			actual, _ = file_identity(python.resolve(strict=True), deadline, 64 * 1024 * 1024)
			if actual != selection["python_sha256"]:
				return {"status": "unchecked", "reason": "runtime"}
	except (OSError, ValueError, KeyError):
		return {"status": "unchecked", "reason": "runtime"}
	return _fresh_completed_report("ruff", bound, request, deadline)


def _ruff_python_path_is_current(
	selection: dict[str, Any], python: Path, request: dict[str, Any], settings: dict[str, Any]
) -> bool:
	if not python.is_absolute() or ".." in python.parts:
		return False
	baseline = settings.get("baseline_python")
	if isinstance(baseline, str) and python == Path(baseline):
		return True
	root = Path(request["root"])
	root_key = hashlib.sha256(str(root).casefold().encode("utf-8")).hexdigest()[:32]
	runtime = gate_cache_root(request) / "runtimes" / root_key / selection["runtime_fingerprint"]
	executable = "Scripts/python.exe" if os.name == "nt" else "bin/python"
	return python == runtime / executable


def _validate_secrets(
	report: dict[str, Any],
	request: dict[str, Any],
	settings: dict[str, Any],
	deadline: float,
	release_inventories: dict[str, dict[str, Any]],
) -> dict[str, Any]:
	from secret_scan.results import REASONS as SECRET_REASONS
	from secret_scan.results import STATUS_EXIT as SECRET_STATUS_EXIT
	from secret_scan.results import unchecked as unchecked_secrets
	from secret_scan.results import validate_result as validate_secrets

	reason = report.get("reason")
	if (
		report.get("status") == "unchecked"
		and isinstance(reason, str)
		and reason in SECRET_REASONS | {"stale_result"}
		and report == unchecked_secrets(reason)
	):
		return {"check": "secrets", "status": "unchecked", "reason": reason}
	validation_request = {
		"schema": 1,
		"root": request["root"],
		"files": [item for item in request["files"] if item["sha256"] is not None],
		"baseline": {"policy_release": settings["baseline_release"]},
	}
	not_applicable = _fresh_not_applicable(
		report, "secrets", bool(validation_request["files"]), request, deadline
	)
	if not_applicable is not None:
		return not_applicable
	validated = validate_secrets(
		json.dumps(report),
		SECRET_STATUS_EXIT.get(report.get("status", ""), 2),
		validation_request,
		settings["provider_release"],
		deadline,
	)
	bound = _release_bound(validated, request, deadline, "secrets", release_inventories)
	return _fresh_completed_report("secrets", bound, request, deadline)
