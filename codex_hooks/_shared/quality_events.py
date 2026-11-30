"""quality events interface."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

if __package__ in {None, ""}:
	sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from _shared.quality_completion import shell_exit_code
from _shared.quality_diagnostics import failure, scope
from _shared.quality_event_snapshots import (
	_clear_owned_snapshots as _clear_owned_snapshots,
)
from _shared.quality_event_snapshots import (
	_recover_finished_snapshots as _recover_finished_snapshots,
)
from _shared.quality_event_snapshots import (
	capture_shell_snapshot as capture_shell_snapshot,
)
from _shared.quality_event_snapshots import (
	changed_shell_files as changed_shell_files,
)
from _shared.quality_event_snapshots import (
	clear_session_snapshots as clear_session_snapshots,
)
from _shared.quality_event_snapshots import (
	clear_snapshot as clear_snapshot,
)
from _shared.quality_event_snapshots import (
	clear_turn_snapshots as clear_turn_snapshots,
)
from _shared.quality_event_snapshots import (
	discard_shell_snapshot as discard_shell_snapshot,
)
from _shared.quality_event_snapshots import (
	publish_snapshot as publish_snapshot,
)
from _shared.quality_event_snapshots import (
	read_shell_snapshots as read_shell_snapshots,
)
from _shared.quality_event_snapshots import (
	shell_event_key as shell_event_key,
)
from _shared.quality_event_snapshots import (
	shell_state_location as shell_state_location,
)
from _shared.quality_event_snapshots import (
	snapshot_digest as snapshot_digest,
)
from _shared.quality_event_snapshots import (
	snapshot_entry_limit as snapshot_entry_limit,
)
from _shared.quality_event_snapshots import (
	snapshot_tree as snapshot_tree,
)
from _shared.quality_event_snapshots import (
	state_transaction as state_transaction,
)
from _shared.quality_event_snapshots import (
	validate_snapshot_owner as validate_snapshot_owner,
)
from _shared.quality_events_common import (
	EXECUTION_ENVELOPE as EXECUTION_ENVELOPE,
)
from _shared.quality_events_common import (
	MAX_BATCH_BYTES as MAX_BATCH_BYTES,
)
from _shared.quality_events_common import (
	MAX_EVENT_BYTES as MAX_EVENT_BYTES,
)
from _shared.quality_events_common import (
	MAX_EVENT_ID_CHARS as MAX_EVENT_ID_CHARS,
)
from _shared.quality_events_common import (
	MAX_FILE_BYTES as MAX_FILE_BYTES,
)
from _shared.quality_events_common import (
	MAX_FILES as MAX_FILES,
)
from _shared.quality_events_common import (
	MAX_PATH_CHARS as MAX_PATH_CHARS,
)
from _shared.quality_events_common import (
	MAX_SNAPSHOT_BYTES as MAX_SNAPSHOT_BYTES,
)
from _shared.quality_events_common import (
	MAX_SNAPSHOT_ENTRIES as MAX_SNAPSHOT_ENTRIES,
)
from _shared.quality_events_common import (
	PROJECT_MARKERS as PROJECT_MARKERS,
)
from _shared.quality_events_common import (
	SCHEMA as SCHEMA,
)
from _shared.quality_events_common import (
	SNAPSHOT_DEADLINE_SECONDS as SNAPSHOT_DEADLINE_SECONDS,
)
from _shared.quality_events_common import (
	SNAPSHOT_EXCLUDED_DIRS as SNAPSHOT_EXCLUDED_DIRS,
)
from _shared.quality_events_common import (
	STALE_INCOMPLETE_SNAPSHOT_SECONDS as STALE_INCOMPLETE_SNAPSHOT_SECONDS,
)
from _shared.quality_events_common import (
	AttributionError as AttributionError,
)
from _shared.quality_events_common import (
	content_record as content_record,
)
from _shared.quality_events_common import (
	is_junction as is_junction,
)
from _shared.quality_events_common import (
	project_root as project_root,
)
from _shared.quality_events_common import (
	safe_path as safe_path,
)


def text_execution_result(response: str) -> tuple[int, str] | None:
	"""Read the observed Codex envelope without interpreting its output as status."""
	match = EXECUTION_ENVELOPE.match(response)
	if match is None:
		return None
	return int(match[1]), response[match.end() :]


def response_text(response: object) -> str:
	"""Read only documented text wrappers, never stringify arbitrary tool output."""
	if isinstance(response, str):
		if (completed := text_execution_result(response)) is not None:
			return completed[1] if completed[0] == 0 else ""
		return response
	if isinstance(response, dict):
		if response.get("isError") or response.get("exit_code", 0) != 0:
			return ""
		for key in ("output", "text"):
			if isinstance(response.get(key), str):
				return response[key]
		content = response.get("content")
		if isinstance(content, list):
			return "\n".join(response_text(item) for item in content)
	return ""


def patch_paths(command: str) -> list[tuple[str, str]]:
	"""Read patch metadata; source lines prefixed with +/- cannot become paths."""
	lines = command.strip().splitlines()
	if not lines or lines[0] != "*** Begin Patch" or lines[-1] != "*** End Patch":
		raise AttributionError("invalid_patch")
	paths: list[tuple[str, str]] = []
	for line in lines[1:-1]:
		for prefix, operation in (
			("*** Add File: ", "added"),
			("*** Update File: ", "modified"),
			("*** Delete File: ", "deleted"),
		):
			if line.startswith(prefix):
				paths.append((line[len(prefix) :], operation))
		if line.startswith("*** Move to: "):
			if not paths or paths[-1][1] != "modified":
				raise AttributionError("invalid_patch")
			paths[-1] = (line[len("*** Move to: ") :], "renamed")
	if not paths:
		raise AttributionError("invalid_patch")
	return paths


def attribute_patch(payload: dict[str, Any]) -> list[dict[str, Any]]:
	tool_input = payload.get("tool_input")
	if not isinstance(tool_input, dict) or not isinstance(tool_input.get("command"), str):
		raise AttributionError("invalid_patch")
	text = response_text(payload.get("tool_response"))
	if not text.startswith("Success. Updated the following files:"):
		raise AttributionError("mutation_not_confirmed")
	cwd = Path(tool_input.get("workdir") or payload["cwd"]).resolve()
	confirmed = set(text.splitlines()[1:])
	files: dict[str, dict[str, Any]] = {}
	for raw, operation in patch_paths(tool_input["command"]):
		letter = {"added": "A", "modified": "M", "renamed": "M", "deleted": "D"}[operation]
		if f"{letter} {raw}" not in confirmed:
			raise AttributionError("mutation_not_confirmed")
		path, root = safe_path(raw, cwd)
		key = os.path.normcase(str(path))
		if key not in files:
			files[key] = content_record(path, root, operation)
		if len(files) > MAX_FILES:
			raise AttributionError(
				"file_count_limit",
				limit_dimension="file_count",
				observed=len(files),
				allowed=MAX_FILES,
			)
	if sum(item["size"] for item in files.values()) > MAX_BATCH_BYTES:
		raise AttributionError(
			"batch_size_limit",
			limit_dimension="batch_bytes",
			observed=sum(item["size"] for item in files.values()),
			allowed=MAX_BATCH_BYTES,
		)
	return list(files.values())


def classify_shell_result(code: int | None, files: list[dict[str, Any]]) -> dict[str, Any]:
	"""Report attributed changes only when the shell call completed successfully."""
	diagnostic = {"operation": "shell_completion", "phase": "post"}
	if code is None:
		return {
			"status": "unchecked",
			"reason": "mutation_not_confirmed",
			"files": files,
			"diagnostic": diagnostic,
		}
	if code != 0:
		if not files:
			return {"status": "not_applicable", "reason": "no_changes", "files": []}
		return {
			"status": "unchecked",
			"reason": "mutation_failed",
			"files": files,
			"diagnostic": diagnostic,
		}
	return {"status": "attributed", "files": files}


def attribute_shell(
	payload: dict[str, Any], state_dir: Path, *, deadline: float | None = None
) -> dict[str, Any]:
	"""Pair shell events by session/call identity, independent of command syntax."""
	key = shell_event_key(payload)
	root, group, state_path = shell_state_location(payload, state_dir, key)
	event = payload.get("hook_event_name")
	if event == "PreToolUse":
		unconfirmed = capture_shell_snapshot(
			root,
			state_dir,
			group,
			state_path,
			session_id=payload["session_id"],
			turn_id=payload.get("turn_id"),
			tool_use_id=payload.get("tool_use_id"),
			deadline=deadline,
		)
		return {
			"status": "pending",
			"files": [],
			"warnings": (
				[{"check": "attribution", "status": "unchecked", "reason": "abandoned_shell_call"}]
				if unconfirmed
				else []
			),
		}
	if event != "PostToolUse":
		return {"status": "not_applicable", "reason": "unsupported_event", "files": []}
	before, after, concurrent = read_shell_snapshots(
		root,
		state_dir,
		group,
		state_path,
		deadline=deadline,
		expected_owner={
			name: payload[name]
			for name in ("session_id", "turn_id", "tool_use_id")
			if name in payload
		},
	)
	files = changed_shell_files(root, before, after)
	return {
		**classify_shell_result(shell_exit_code(payload, deadline=deadline), files),
		"write_allowed": not concurrent,
	}


def attribute(
	payload: object, *, state_dir: Path | None = None, deadline: float | None = None
) -> dict[str, Any]:
	"""Return a complete handoff or an explicit incomplete/inapplicable status."""
	result: dict[str, Any] = {
		"schema": SCHEMA,
		"status": "unchecked",
		"files": [],
		**scope(payload),
	}
	if not isinstance(payload, dict) or not isinstance(payload.get("cwd"), str):
		return {**result, "reason": "invalid_event"}
	result["event"] = {
		"turn_id": payload.get("turn_id"),
		"session_id": payload.get("session_id"),
		"tool_use_id": payload.get("tool_use_id"),
		"tool_name": payload.get("tool_name"),
		"hook_event_name": payload.get("hook_event_name"),
	}
	if payload.get("tool_name") == "Bash":
		try:
			if state_dir is None:
				raise AttributionError("snapshot_not_configured")
			result["root"] = str(project_root(Path(payload["cwd"])))
			return {**result, **attribute_shell(payload, state_dir, deadline=deadline)}
		except AttributionError as error:
			return {
				**result,
				**failure(
					error,
					"snapshot_pre"
					if payload.get("hook_event_name") == "PreToolUse"
					else "snapshot_post",
				),
			}
		except (OSError, ValueError, KeyError, TypeError) as error:
			return {
				**result,
				**failure(
					error,
					"snapshot_pre"
					if payload.get("hook_event_name") == "PreToolUse"
					else "snapshot_post",
					"unreadable_event_or_file",
				),
			}
	if payload.get("tool_name") not in {"apply_patch", "Edit", "Write"}:
		return {**result, "status": "not_applicable", "reason": "unsupported_tool"}
	if payload.get("hook_event_name") != "PostToolUse":
		return {**result, "status": "not_applicable", "reason": "pre_edit"}
	try:
		files = attribute_patch(payload)
	except AttributionError as error:
		return {**result, **failure(error, "patch_inputs")}
	except (OSError, ValueError, KeyError, TypeError) as error:
		return {**result, **failure(error, "patch_inputs", "unreadable_event_or_file")}
	return {**result, "status": "attributed", "files": files}


def read_event() -> object:
	"""Bound ingress before JSON parsing; errors contain no source fragments."""
	content = sys.stdin.buffer.read(MAX_EVENT_BYTES + 1)
	if len(content) > MAX_EVENT_BYTES:
		raise AttributionError(
			"event_size_limit",
			limit_dimension="event_bytes",
			observed=len(content),
			allowed=MAX_EVENT_BYTES,
		)
	try:
		return json.loads(content)
	except (json.JSONDecodeError, UnicodeError) as error:
		raise AttributionError("invalid_json") from error


def main() -> None:
	parser = argparse.ArgumentParser()
	parser.add_argument("--state-dir", type=Path)
	arguments = parser.parse_args()
	try:
		result = attribute(read_event(), state_dir=arguments.state_dir)
	except AttributionError as error:
		result = {"schema": SCHEMA, "status": "unchecked", "reason": str(error), "files": []}
	sys.stdout.write(json.dumps(result, ensure_ascii=True) + "\n")


if __name__ == "__main__":
	main()
