"""quality background interface."""

from __future__ import annotations

import os
import subprocess
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path
from time import monotonic, sleep, time
from typing import Any

from python_types.freshness import plain_path
from python_types.inputs import input_identities, snapshot_inputs
from python_types.results import unchecked

from . import quality_background_state as state
from .quality_background_common import (
	FILE_FINDING_CHECKS as FILE_FINDING_CHECKS,
)
from .quality_background_common import (
	_children as _children,
)
from .quality_background_findings import (
	_finding_key as _finding_key,
)
from .quality_background_findings import (
	_finding_signature as _finding_signature,
)
from .quality_background_findings import (
	_finding_state as _finding_state,
)
from .quality_background_findings import (
	_new_builtin_report as _new_builtin_report,
)
from .quality_background_findings import (
	_new_findings_report as _new_findings_report,
)
from .quality_background_findings import (
	_new_ruff_file as _new_ruff_file,
)
from .quality_background_findings import (
	_new_ruff_report as _new_ruff_report,
)
from .quality_background_findings import (
	_new_secret_file as _new_secret_file,
)
from .quality_background_findings import (
	_new_secret_report as _new_secret_report,
)
from .quality_background_findings import (
	_path_signatures as _path_signatures,
)
from .quality_background_findings import (
	_prior_signatures as _prior_signatures,
)
from .quality_background_findings import (
	_reader_finding_identities as _reader_finding_identities,
)
from .quality_background_findings import (
	_ruff_finding_identities as _ruff_finding_identities,
)
from .quality_background_findings import (
	_secret_finding_identities as _secret_finding_identities,
)
from .quality_background_findings import (
	_signature_list as _signature_list,
)
from .quality_background_findings import (
	_visible_report as _visible_report,
)
from .quality_background_release import (
	_release_bound as _release_bound,
)
from .quality_background_release import (
	_release_tool_matches as _release_tool_matches,
)
from .quality_background_validation import (
	_completed_reports as _completed_reports,
)
from .quality_background_validation import (
	_composite_reports as _composite_reports,
)
from .quality_background_validation import (
	_fresh_completed_report as _fresh_completed_report,
)
from .quality_background_validation import (
	_fresh_inputs as _fresh_inputs,
)
from .quality_background_validation import (
	_fresh_not_applicable as _fresh_not_applicable,
)
from .quality_background_validation import (
	_fresh_validation_inputs as _fresh_validation_inputs,
)
from .quality_background_validation import (
	_not_applicable as _not_applicable,
)
from .quality_background_validation import (
	_ruff_python_path_is_current as _ruff_python_path_is_current,
)
from .quality_background_validation import (
	_unchecked_reports as _unchecked_reports,
)
from .quality_background_validation import (
	_validate_builtin as _validate_builtin,
)
from .quality_background_validation import (
	_validate_check as _validate_check,
)
from .quality_background_validation import (
	_validate_legacy_security as _validate_legacy_security,
)
from .quality_background_validation import (
	_validate_ruff as _validate_ruff,
)
from .quality_background_validation import (
	_validate_secrets as _validate_secrets,
)
from .quality_background_validation import (
	_validate_types as _validate_types,
)
from .quality_background_validation import (
	_validation_error_reason as _validation_error_reason,
)
from .quality_background_validation import (
	check_enabled as check_enabled,
)
from .quality_background_validation import (
	current_inputs as current_inputs,
)
from .quality_background_validation import (
	selected_checks as selected_checks,
)
from .quality_diagnostics import failure, scope
from .quality_settings import load_settings
from .quality_storage import StorageBusyError, directory_transaction


@dataclass(frozen=True)
class BackgroundSession:
	"""Bind per-session identity to the settings and state that own its jobs."""

	settings_path: Path
	state_dir: Path
	session_id: object
	origin_event: object = None


def pending(checks: list[str] | None = None) -> dict[str, Any]:
	return {
		"check": "types" if checks is None or checks == ["types"] else "background",
		"status": "pending",
	}


def launch(directory: Path, event_id: str) -> None:
	"""Start an intentionally asynchronous one-shot supervisor without inherited pipes."""
	_children[:] = [child for child in _children if child.poll() is None]
	child = subprocess.Popen(
		[
			sys.executable,
			"-B",
			str(Path(__file__).with_name("quality_background_worker.py")),
			str(directory),
			event_id,
		],
		stdin=subprocess.DEVNULL,
		stdout=subprocess.DEVNULL,
		stderr=subprocess.DEVNULL,
		close_fds=True,
		start_new_session=os.name != "nt",
		creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
	)
	_children.append(child)


def queue_document(
	root: Path,
	inputs: list[dict[str, Any]],
	previous: dict[str, Any] | None,
	settings: dict[str, Any],
	settings_path: Path,
	session_id: str,
	retry: int,
	checks: list[str],
) -> dict[str, Any]:
	audience = state.identity(session_id)
	waiting = (
		[name for name in previous["audiences"] if name not in previous["acknowledged"]]
		if previous
		else []
	)
	audiences = list(dict.fromkeys([*waiting, audience]))
	if len(audiences) > state.MAX_AUDIENCES:
		raise ValueError("limits")
	if previous:
		if previous["status"] == "pending":
			state.signal_cancel(Path(previous["request"]["cancel_path"]))
	event_id = str(uuid.uuid4())
	cancel_path = state.cancellation_path(event_id)
	if cancel_path.is_relative_to(root):
		raise ValueError("unsafe_path")
	plain_path(cancel_path)
	request = {
		"schema": state.BACKGROUND_SCHEMA,
		"mode": "background",
		"event_id": event_id,
		"root": str(root),
		"files": inputs,
		"cancel_path": str(cancel_path),
		"deadline_unix_ms": int((time() + state.WORK_SECONDS) * 1000),
		"baseline": {"policy_release": settings["baseline_release"]},
	}
	return {
		"schema": 1,
		"checks": checks,
		"request": request,
		"settings_path": str(settings_path.absolute()),
		"settings": settings,
		"session_id": session_id,
		"audiences": audiences,
		"acknowledged": [],
		"retry": retry,
		"status": "pending",
		"wire": None,
		"report": None,
		"last_findings": _prior_signatures(previous, audiences) if previous else {},
	}


def schedule(
	root: Path,
	files: object,
	*,
	session: BackgroundSession,
	deadline: float,
	retry: int = 0,
	checks: object = None,
) -> dict[str, Any]:
	"""Retain unverified paths; a lease admits the replacement only after cleanup."""
	operation = "background_identity"
	try:
		audience = state.identity(session.session_id)
		operation = "background_settings"
		settings = load_settings(session.settings_path)["current"]
		selected = selected_checks(settings, checks)
		if not selected:
			return {"check": "types", "status": "not_applicable"}
		operation = "background_inputs"
		root = root.resolve(strict=True)
		inputs = snapshot_inputs(root, files, deadline)
		operation = "background_state"
		directory = state.owned_directory(session.state_dir, root)
		state.subscribe(session.state_dir, audience, root, deadline=deadline)
		document = prepare_job(
			root, inputs, directory, settings, session, retry, deadline, selected
		)
		operation = "background_launch"
		launch(directory, document["request"]["event_id"])
		return pending(document["checks"])
	except (OSError, ValueError, TypeError, KeyError) as error:
		return {
			"check": "types" if checks is None else "background",
			**failure(error, operation, "background_unavailable"),
			"root": str(root),
		}


def prepare_job(
	root: Path,
	inputs: list[dict[str, Any]],
	directory: Path,
	settings: dict[str, Any],
	session: BackgroundSession,
	retry: int,
	deadline: float,
	checks: list[str],
) -> dict[str, Any]:
	"""Hash outside the metadata lock, then compare the generation before publishing."""
	from python_types.freshness import check_deadline

	path = directory / "latest.json"
	while True:
		check_deadline(deadline)
		with directory_transaction(directory):
			previous = state.read(path, deadline=deadline) if path.exists() else None
		paths = set(input_identities(inputs))
		job_checks = list(checks)
		if previous and set(previous["audiences"]) - set(previous["acknowledged"]):
			paths.update(item["path"] for item in previous["request"]["files"])
			previous_checks = previous.get("checks", ["types"])
			selected_checks = set(job_checks)
			selected_checks.update(
				name for name in previous_checks if check_enabled(settings, name)
			)
			job_checks = [name for name in state.BACKGROUND_CHECK_ORDER if name in selected_checks]
		current = current_inputs(root, sorted(paths), deadline)
		with directory_transaction(directory):
			latest = state.read(path, deadline=deadline) if path.exists() else None
			if latest != previous:
				continue
			document = queue_document(
				root,
				current,
				previous,
				settings,
				session.settings_path,
				str(session.session_id),
				retry,
				job_checks,
			)
			document["origin_event"] = scope(session.origin_event).get("event", {})
			state.write(path, document)
			return document


def acknowledge(
	directory: Path,
	event_id: str,
	audience: str,
	signatures: dict[str, dict[str, list[str]] | list[str] | None],
	*,
	deadline: float | None = None,
) -> bool:
	with directory_transaction(directory):
		document = state.read(directory / "latest.json", deadline=deadline)
		if document["request"]["event_id"] != event_id:
			return False
		if audience not in document["acknowledged"]:
			document["acknowledged"].append(audience)
		last = _finding_state(document["last_findings"].get(audience))
		for check, value in signatures.items():
			if value is None:
				last.pop(check, None)
			elif check in FILE_FINDING_CHECKS:
				if not isinstance(value, dict):
					last.pop(check, None)
					continue
				paths = _path_signatures(last.get(check))
				for path, current in value.items():
					if current:
						paths[path] = current
					else:
						paths.pop(path, None)
				if paths:
					last[check] = paths
				else:
					last.pop(check, None)
			else:
				last[check] = _signature_list(value)
		document["last_findings"][audience] = last
		state.write(directory / "latest.json", document)
		return True


def _retry_if_stale(
	reports: list[dict[str, Any]],
	document: dict[str, Any],
	session: BackgroundSession,
	deadline: float,
) -> dict[str, Any] | None:
	if document["retry"] != 0 or not any(
		report.get("reason") in {"stale_result", "stale_input"} for report in reports
	):
		return None
	request = document["request"]
	root = Path(request["root"])
	return schedule(
		root,
		current_inputs(root, [item["path"] for item in request["files"]], deadline),
		session=BackgroundSession(session.settings_path, session.state_dir, document["session_id"]),
		deadline=deadline,
		retry=1,
		checks=document.get("checks", ["types"]),
	)


def _visible_reports(
	reports: list[dict[str, Any]],
	document: dict[str, Any],
	directory: Path,
	audience: str,
	include_clean: bool,
	*,
	deadline: float | None = None,
) -> list[dict[str, Any]] | None:
	previous = _finding_state(document.get("last_findings", {}).get(audience))
	checks = document.get("checks", ["types"])
	tracked_checks = [*checks, *(["builtin_secrets"] if "secrets" in checks else [])]
	input_paths = [item["path"] for item in document["request"].get("files", [])]
	signatures: dict[str, dict[str, list[str]] | list[str] | None] = {
		report["check"]: _finding_signature(report["check"], report, input_paths)
		for report in reports
		if report.get("status") in {"passed", "failed", "not_applicable", "waived"}
	}
	for name in set(tracked_checks) - {report["check"] for report in reports}:
		signatures[name] = None
	if not acknowledge(
		directory,
		document["request"]["event_id"],
		audience,
		signatures,
		deadline=deadline,
	):
		return [pending(document.get("checks", ["types"]))]
	visible = []
	for report in reports:
		name = report["check"]
		selected = _visible_report(report, signatures.get(name), previous.get(name), include_clean)
		if selected is not None:
			visible.append(selected)
	return visible or (reports if include_clean else None)


def deliver(
	directory: Path,
	document: dict[str, Any],
	audience: str,
	session: BackgroundSession,
	settings: dict[str, Any],
	deadline: float,
	include_clean: bool = False,
) -> list[dict[str, Any]] | None:
	reports = _completed_reports(document, settings, deadline)
	retry = _retry_if_stale(reports, document, session, deadline)
	if retry is not None:
		return [retry]
	for report in reports:
		if report.get("status") == "unchecked":
			report["input_paths"] = [item["path"] for item in document["request"]["files"]]
			report.setdefault("event", document.get("origin_event", {}))
			report.setdefault("background_event_id", document["request"]["event_id"])
			report.setdefault("phase", "validate")
			report["writes_may_have_occurred"] = False
			report.setdefault(
				"diagnostic", {"operation": "provider_validate", "phase": "background"}
			)
	return _visible_reports(
		reports, document, directory, audience, include_clean, deadline=deadline
	)


def collect_root(
	directory: Path,
	audience: str,
	session: BackgroundSession,
	settings: dict[str, Any],
	deadline: float,
	drain: bool,
	include_clean: bool = False,
) -> list[dict[str, Any]] | None:
	while True:
		document = state.read(directory / "latest.json", deadline=deadline)
		if audience not in document["audiences"] or audience in document["acknowledged"]:
			return None
		if document["settings"] != settings:
			state.signal_cancel(Path(document["request"]["cancel_path"]))
		if document["status"] == "pending":
			if not drain:
				return None
			if (
				monotonic() >= deadline
				or time() * 1000
				> document["request"]["deadline_unix_ms"] + state.CLEANUP_SECONDS * 1000
			):
				state.signal_cancel(Path(document["request"]["cancel_path"]))
				return [
					{
						"check": "background",
						"status": "unchecked",
						"reason": "deadline",
						"diagnostic": {"operation": "background_collect", "phase": "background"},
					}
				]
			sleep(state.POLL_SECONDS)
			continue
		reports = deliver(
			directory,
			document,
			audience,
			session,
			settings,
			min(deadline, monotonic() + state.DELIVERY_SECONDS),
			include_clean,
		)
		if reports is not None and any(report["status"] == "pending" for report in reports):
			if drain:
				continue
			return None
		return reports


def _collection_failure(error: OSError | ValueError | TypeError | KeyError) -> dict[str, Any]:
	if isinstance(error, state.DeadlineError):
		reason = "deadline"
	elif isinstance(error, StorageBusyError):
		reason = "background_state_busy"
	elif isinstance(error, OSError):
		reason = "background_state_io"
	else:
		reason = (
			"background_state_links"
			if str(error) == "background_state_links"
			else "invalid_background_state"
		)
	reason = failure(error, "background_collect", reason)["reason"]
	result = unchecked(reason)
	if isinstance(error, state.DeadlineError):
		result["check"] = "background"
	result["diagnostic"] = {
		**failure(error, "background_collect", reason)["diagnostic"],
		"phase": "background",
	}
	return result


def _cancellation_failure(error: OSError | ValueError | TypeError | KeyError) -> dict[str, Any]:
	if isinstance(error, ValueError) and str(error) == "process_cleanup":
		return unchecked("process_cleanup")
	return _collection_failure(error)


def collect(
	*,
	session: BackgroundSession,
	deadline: float,
	drain: bool = False,
	include_clean: bool = False,
) -> list[dict[str, Any]]:
	"""Deliver only at an active boundary, after independent current-file validation."""
	reports: list[dict[str, Any]] = []
	try:
		audience = state.identity(session.session_id)
		settings = load_settings(session.settings_path)["current"]
		roots = state.roots_for(session.state_dir, audience, deadline=deadline)
	except (OSError, ValueError, TypeError, KeyError) as error:
		return [_collection_failure(error)]
	for root in roots:
		if monotonic() >= deadline:
			reports.append(
				{
					"check": "background",
					"status": "unchecked",
					"reason": "deadline",
					"diagnostic": {"operation": "background_collect", "phase": "background"},
				}
			)
			break
		try:
			directory = state.owned_directory(session.state_dir, root)
			report = collect_root(
				directory, audience, session, settings, deadline, drain, include_clean
			)
		except (OSError, ValueError, TypeError, KeyError) as error:
			reports.append(_collection_failure(error))
			if isinstance(error, state.DeadlineError):
				break
			continue
		if report is not None:
			reports.extend(report)
	return reports


def cancel_root(directory: Path, deadline: float, *, event_id: str | None = None) -> None:
	"""Retire metadata after the root's supervised analysis has released ownership."""
	document = state.read(directory / "latest.json", deadline=deadline)
	if event_id is not None and document["request"]["event_id"] != event_id:
		return
	state.signal_cancel(Path(document["request"]["cancel_path"]))
	with state.reader_lease(directory, deadline) as acquired:
		if not acquired:
			raise ValueError("process_cleanup")
		with directory_transaction(directory):
			latest = state.read(directory / "latest.json", deadline=deadline)
			if latest["request"]["event_id"] != document["request"]["event_id"]:
				raise ValueError("concurrent_edit")
			latest.update(
				status="retired",
				wire=None,
				report=unchecked("cancelled"),
				acknowledged=list(latest["audiences"]),
			)
			state.write(directory / "latest.json", latest)
		Path(document["request"]["cancel_path"]).unlink(missing_ok=True)


def cancel_session(*, session: BackgroundSession, deadline: float) -> list[dict[str, Any]]:
	try:
		audience = state.identity(session.session_id)
		roots = state.roots_for(session.state_dir, audience, deadline=deadline)
	except (OSError, ValueError, TypeError, KeyError) as error:
		return [_collection_failure(error)]
	reports: list[dict[str, Any]] = []
	for root in roots:
		if monotonic() >= deadline:
			reports.append(
				{
					"check": "background",
					"status": "unchecked",
					"reason": "deadline",
					"diagnostic": {"operation": "background_collect", "phase": "background"},
				}
			)
			break
		try:
			directory = state.owned_directory(session.state_dir, root)
			with directory_transaction(directory):
				document = state.read(directory / "latest.json", deadline=deadline)
				if audience in document["audiences"] and audience not in document["acknowledged"]:
					document["acknowledged"].append(audience)
					state.write(directory / "latest.json", document)
				waiting = set(document["audiences"]) - set(document["acknowledged"])
			if not waiting:
				cancel_root(directory, deadline, event_id=document["request"]["event_id"])
		except (OSError, ValueError, TypeError, KeyError) as error:
			reports.append(_cancellation_failure(error))
	return reports


def cancel_all(*, settings_path: Path, state_dir: Path, deadline: float) -> None:
	"""Rollback owns only jobs launched from this exact settings document."""
	root = state_dir / "background" / "roots"
	if not root.exists():
		return
	plain_path(root)
	for path in root.glob("*/latest.json"):
		if monotonic() >= deadline:
			raise state.DeadlineError("deadline")
		document = state.read(path, deadline=deadline)
		if document["settings_path"] == str(settings_path.absolute()):
			cancel_root(path.parent, deadline)
