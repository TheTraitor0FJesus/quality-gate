"""quality feedback interface."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from _shared.quality_diagnostics import retain
from _shared.quality_events import MAX_EVENT_ID_CHARS
from _shared.quality_settings import MANAGED_BY
from _shared.quality_storage import atomic_json, directory_transaction

from .quality_feedback_common import (
	ACTION_REQUIRED as ACTION_REQUIRED,
)
from .quality_feedback_common import (
	CHECKS as CHECKS,
)
from .quality_feedback_common import (
	FINGERPRINT as FINGERPRINT,
)
from .quality_feedback_common import (
	FIRST_CONTROL_CODE as FIRST_CONTROL_CODE,
)
from .quality_feedback_common import (
	MAX_CONTEXT_CHARS as MAX_CONTEXT_CHARS,
)
from .quality_feedback_common import (
	MAX_DELIVERY_STATE_BYTES as MAX_DELIVERY_STATE_BYTES,
)
from .quality_feedback_common import (
	MAX_INTEGRITY_FINDINGS as MAX_INTEGRITY_FINDINGS,
)
from .quality_feedback_common import (
	MAX_PATH_CHARS as MAX_PATH_CHARS,
)
from .quality_feedback_common import (
	MAX_SECRET_FINDINGS as MAX_SECRET_FINDINGS,
)
from .quality_feedback_common import (
	MAX_TYPE_FINDINGS as MAX_TYPE_FINDINGS,
)
from .quality_feedback_common import (
	MYPY_RULE as MYPY_RULE,
)
from .quality_feedback_common import (
	RECOVERY as RECOVERY,
)
from .quality_feedback_common import (
	RULE as RULE,
)
from .quality_feedback_common import (
	UNCHECKED_ACTION_REQUIRED as UNCHECKED_ACTION_REQUIRED,
)
from .quality_feedback_common import (
	_reason as _reason,
)
from .quality_feedback_lines import (
	builtin_lines as builtin_lines,
)
from .quality_feedback_lines import (
	integrity_lines as integrity_lines,
)
from .quality_feedback_lines import (
	report_lines as report_lines,
)
from .quality_feedback_lines import (
	ruff_lines as ruff_lines,
)
from .quality_feedback_lines import (
	safe_relative as safe_relative,
)
from .quality_feedback_lines import (
	secret_finding_line as secret_finding_line,
)
from .quality_feedback_lines import (
	secret_lines as secret_lines,
)
from .quality_feedback_lines import (
	security_lines as security_lines,
)
from .quality_feedback_lines import (
	typing_lines as typing_lines,
)
from .quality_feedback_lines import (
	unchecked_lines as unchecked_lines,
)
from .quality_feedback_lines import (
	unchecked_scope as unchecked_scope,
)


def runtime_directory() -> Path:
	"""Keep retained reports and snapshots outside repositories and active sources."""
	if os.name == "nt":
		base = os.environ.get("LOCALAPPDATA")
	else:
		base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
	if not base:
		raise OSError("runtime_directory_unavailable")
	return Path(base) / "codex-python-quality"


def delivery_provenance(
	reports: list[dict[str, Any]], settings: dict[str, Any]
) -> dict[str, Any] | None:
	"""Identify unresolved Ruff or integrity findings for safe repeat compaction."""
	writers = [report for report in reports if report.get("check") == "ruff"]
	integrity = [report for report in reports if report.get("check") == "integrity"]
	tracked = [*writers, *integrity]
	if not any(report.get("status") == "failed" for report in tracked):
		return None
	if any(
		report.get("status") == "failed"
		for report in reports
		if report.get("check") not in {"ruff", "integrity"}
	):
		return None
	if any(
		report.get("status") not in {"passed", "failed", "not_applicable"}
		for report in reports
		if report.get("check") not in {"ruff", "integrity"}
	) or any(
		report.get("status") not in {"passed", "failed", "not_applicable"} for report in tracked
	):
		return None
	writer_proof = []
	for writer in writers:
		item = {
			name: writer.get(name)
			for name in ("schema", "status", "root", "engine_version", "selections", "inputs")
		}
		item["files"] = [
			{
				name: file.get(name)
				for name in (
					"path",
					"status",
					"sha256",
					"coverage",
					"component",
					"selection",
					"format",
					"findings",
				)
			}
			for file in writer["files"]
		]
		writer_proof.append(item)
	integrity_proof = [
		{
			"root": report.get("root"),
			"status": report.get("status"),
			"findings": [
				{name: finding.get(name) for name in ("path", "line")}
				for finding in report.get("findings", [])
			],
		}
		for report in integrity
	]
	return {"settings": settings, "writers": writer_proof, "integrity": integrity_proof}


def remember_delivery(path: Path, key: str, signature: str | None) -> bool:
	"""Keep one bounded presentation receipt; never store or reuse a check verdict."""
	with directory_transaction(path.parent):
		previous: dict[str, Any] = {}
		if path.exists():
			with path.open("rb") as source:
				content = source.read(MAX_DELIVERY_STATE_BYTES + 1)
			if len(content) > MAX_DELIVERY_STATE_BYTES:
				return False
			previous = json.loads(content)
			if (
				not isinstance(previous, dict)
				or previous.get("schema") != 1
				or previous.get("managed_by") != MANAGED_BY
			):
				return False
		atomic_json(
			path, {"schema": 1, "managed_by": MANAGED_BY, "key": key, "signature": signature}
		)
		return (
			signature is not None
			and previous.get("key") == key
			and previous.get("signature") == signature
		)


def deliver_feedback(
	event: str,
	reports: list[dict[str, Any]],
	*,
	session_id: object,
	settings: dict[str, Any],
	state_dir: Path,
	evidence_dir: Path | None = None,
) -> dict[str, Any] | None:
	"""Compact unchanged failures only after the selected checks have completed."""
	result = feedback(event, reports, evidence_dir=evidence_dir)
	if (
		event != "PostToolUse"
		or not isinstance(session_id, str)
		or not 0 < len(session_id) <= MAX_EVENT_ID_CHARS
	):
		return result
	try:
		roots = sorted(
			{
				report["root"]
				for report in reports
				if report.get("check") in {"ruff", "integrity"} and report.get("root")
			}
		)
		if not roots or any(not Path(root).is_absolute() for root in roots):
			return result
		directory = evidence_dir or runtime_directory() / "reports"
		if any(
			path.resolve().is_relative_to(Path(root).resolve())
			for root in roots
			for path in (state_dir, directory)
		):
			return result
		key = hashlib.sha256(
			json.dumps([session_id, roots], ensure_ascii=True).encode()
		).hexdigest()
		proof = delivery_provenance(reports, settings)
		signature = (
			None
			if proof is None
			else hashlib.sha256(
				json.dumps(proof, sort_keys=True, ensure_ascii=True).encode()
			).hexdigest()
		)
		repeated = remember_delivery(state_dir / "feedback" / "latest.json", key, signature)
		if not repeated or result is None:
			return result
		context = result["hookSpecificOutput"]["additionalContext"]
		identity = hashlib.sha256(context.encode("utf-8")).hexdigest()
		path = directory / f"delivery-{identity}.json"
		atomic_json(path, {"schema": 1, "context": context})
		checks = [
			"Ruff" if name == "ruff" else "Integrity"
			for name in ("ruff", "integrity")
			if any(
				report.get("check") == name and report.get("status") == "failed"
				for report in reports
			)
		]
		header = f"{' and '.join(checks)} FAILED: unchanged findings; verification repeated.\n"
		footer = (
			f"\nResolve the remaining findings. Full source-free report: {path}\n{ACTION_REQUIRED}"
		)
		remaining = MAX_CONTEXT_CHARS - len(header) - len(footer)
		if remaining <= 0:
			return result
		first = context.splitlines()[1]
		result["hookSpecificOutput"]["additionalContext"] = header + first[:remaining] + footer
	except (OSError, ValueError, TypeError, KeyError, IndexError):
		# Presentation optimization cannot suppress the original unresolved status.
		return result
	return result


def feedback(
	event: str, reports: list[dict[str, Any]], *, evidence_dir: Path | None = None
) -> dict[str, Any] | None:
	"""Preserve original tool output except when existing security protection blocks."""
	lines, security_block = report_lines(reports)
	for report in reports:
		if report.get("status") == "unchecked":
			try:
				directory = evidence_dir or runtime_directory() / "reports"
				identity, evidence_path = retain(report, directory)
			except OSError:
				identity, evidence_path = "unavailable", None
			lines.append(
				f"Retained diagnostic: id={identity} evidence={evidence_path or 'unavailable'}"
			)
	if not lines:
		return None
	action = (
		UNCHECKED_ACTION_REQUIRED
		if any(" UNCHECKED:" in line for line in lines)
		else ACTION_REQUIRED
	)
	text = "Python quality checks\n" + "\n".join(lines) + "\n" + action
	if len(text) > MAX_CONTEXT_CHARS:
		try:
			directory = evidence_dir or runtime_directory() / "reports"
			identity = hashlib.sha256(text.encode("utf-8")).hexdigest()
			path = directory / f"{identity}.json"
			atomic_json(path, {"schema": 1, "context": text})
			footer = f"\nUnresolved findings remain. Full source-free evidence: {path}\n{action}"
		except OSError:
			footer = (
				"\nUNCHECKED: full evidence could not be retained; unresolved findings remain. "
				"Runtime storage needs recovery.\n" + UNCHECKED_ACTION_REQUIRED
			)
		text = text[: max(0, MAX_CONTEXT_CHARS - len(footer))] + footer
	result: dict[str, Any] = {
		"hookSpecificOutput": {"hookEventName": event, "additionalContext": text},
	}
	if security_block:
		result.update(decision="block", reason=text)
	return result
