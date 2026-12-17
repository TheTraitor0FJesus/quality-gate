from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Literal, cast

from ..core.edit_protocol import EditError
from .cache_copy import _source_owner_marker_is_valid
from .cache_model import (
	_FILE_IDENTITY_COMPONENTS,
	_MAX_NATIVE_CACHE_ACTION_BYTES,
	_NATIVE_CACHE_BODY,
	_SHA256_HEX_LENGTH,
	_SOURCE_DIRECTORY,
	_SOURCE_OWNER_DIRECTORY,
	_SOURCE_PARENT_OWNER_DIRECTORY,
	_SOURCE_ROOT,
	NativeToolCacheError,
	NativeToolCacheOperation,
	NativeToolCacheSelection,
)
from .cache_source import _selected_source_namespace_identity, _validate_source_workspace_ownership
from .cache_storage import _directory_identity, _is_link
from .native_cache_workspace import _SourceWorkspaceIdentity


def _pair_from_payload(value: object) -> tuple[int, int]:
	if (
		isinstance(value, (list, tuple))
		and len(value) == _FILE_IDENTITY_COMPONENTS
		and all(isinstance(part, int) and (not isinstance(part, bool)) for part in value)
	):
		return (int(value[0]), int(value[1]))
	raise NativeToolCacheError("unsafe-source-path")


def _optional_pair_from_payload(value: object) -> tuple[int, int] | None:
	return None if value is None else _pair_from_payload(value)


def _identity_payload(identity: _SourceWorkspaceIdentity) -> dict[str, object]:
	return asdict(identity)


def _identity_from_payload(value: object) -> _SourceWorkspaceIdentity:
	if not isinstance(value, dict) or set(value) != {
		"namespace",
		"namespace_marker",
		"stage_parent",
		"parent_owner_marker",
		"owner_marker",
		"stable_root",
	}:
		raise NativeToolCacheError("unsafe-source-path")
	return _SourceWorkspaceIdentity(
		_pair_from_payload(value["namespace"]),
		_pair_from_payload(value["namespace_marker"]),
		_pair_from_payload(value["stage_parent"]),
		_optional_pair_from_payload(value["parent_owner_marker"]),
		_optional_pair_from_payload(value["owner_marker"]),
		_optional_pair_from_payload(value["stable_root"]),
	)


def _selection_payload(selection: NativeToolCacheSelection) -> dict[str, object]:
	if (
		selection.storage != "persistent"
		or selection._tool not in {"ruff", "mypy"}
		or selection._path_identity is None
		or (selection._marker_identity is None)
		or (not selection.path.is_absolute())
		or (len(selection.namespace_id) != _SHA256_HEX_LENGTH)
		or any(character not in "0123456789abcdef" for character in selection.namespace_id)
	):
		raise NativeToolCacheError("unsafe-source-path")
	return {
		"namespace_id": selection.namespace_id,
		"path": str(selection.path),
		"tool": selection._tool,
		"path_identity": list(selection._path_identity),
		"marker_identity": list(selection._marker_identity),
	}


def _selection_from_payload(value: object) -> NativeToolCacheSelection:
	if not isinstance(value, dict) or set(value) != {
		"namespace_id",
		"path",
		"tool",
		"path_identity",
		"marker_identity",
	}:
		raise NativeToolCacheError("unsafe-source-path")
	path = value["path"]
	tool = value["tool"]
	namespace_id = value["namespace_id"]
	if (
		not isinstance(path, str)
		or not isinstance(tool, str)
		or tool not in {"ruff", "mypy"}
		or (not isinstance(namespace_id, str))
		or (len(namespace_id) != _SHA256_HEX_LENGTH)
		or any(character not in "0123456789abcdef" for character in namespace_id)
	):
		raise NativeToolCacheError("unsafe-source-path")
	selected_path = Path(path)
	if not selected_path.is_absolute() or selected_path.name != namespace_id:
		raise NativeToolCacheError("unsafe-source-path")
	path_identity = _pair_from_payload(value["path_identity"])
	marker_identity = _pair_from_payload(value["marker_identity"])
	return NativeToolCacheSelection(
		namespace_id,
		selected_path,
		"persistent",
		None,
		0.0,
		_tool=cast(Literal["ruff", "mypy"], tool),
		_path_identity=path_identity,
		_marker_identity=marker_identity,
	)


def _source_paths(
	selection: NativeToolCacheSelection,
) -> tuple[Path, Path, Path, Path]:
	stage_parent = selection.path / _SOURCE_DIRECTORY
	stable_root = stage_parent / _SOURCE_ROOT
	owner_marker = stage_parent / _SOURCE_OWNER_DIRECTORY
	parent_owner_marker = stage_parent / _SOURCE_PARENT_OWNER_DIRECTORY
	return (stage_parent, stable_root, owner_marker, parent_owner_marker)


def _source_cleanup_payload(
	selection: NativeToolCacheSelection,
	*,
	expected: _SourceWorkspaceIdentity | None,
) -> bytes:
	payload = {
		"schema": 1,
		"selection": _selection_payload(selection),
		"expected": None if expected is None else _identity_payload(expected),
	}
	return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _capture_source_cleanup_payload(selection: NativeToolCacheSelection) -> bytes | None:
	stage_parent, stable_root, owner_marker, parent_owner_marker = _source_paths(selection)
	if not stage_parent.exists() and (not stage_parent.is_symlink()):
		return None
	try:
		identity = _validate_source_workspace_ownership(
			selection, stage_parent, stable_root, owner_marker, parent_owner_marker
		)
	except NativeToolCacheError:
		if _is_link(stage_parent):
			return None
		stage_identity = _directory_identity(stage_parent)
		if stage_identity is None:
			return None
		try:
			entries = tuple(stage_parent.iterdir())
			namespace_identity = _selected_source_namespace_identity(selection)
			parent_identity = _directory_identity(parent_owner_marker)
			if parent_identity is not None and (
				not _source_owner_marker_is_valid(parent_owner_marker)
			):
				return None
			marker_identity = selection._marker_identity
			if marker_identity is None:
				return None
			if any(entry.name != _SOURCE_PARENT_OWNER_DIRECTORY for entry in entries):
				return None
		except (OSError, NativeToolCacheError):
			return None
		identity = _SourceWorkspaceIdentity(
			namespace_identity, marker_identity, stage_identity, parent_identity, None, None
		)
	return _source_cleanup_payload(selection, expected=identity)


def _register_partial_source_cleanup(
	selection: NativeToolCacheSelection, operation: NativeToolCacheOperation
) -> None:
	cleanup = _capture_source_cleanup_payload(selection)
	if cleanup is not None:
		operation.register_native_cache_cleanup(cleanup)


def _run_native_cache_action(
	operation: NativeToolCacheOperation,
	action: Literal["prepare-source", "prune", "prepare-namespace"],
	request: dict[str, object],
	scope: str,
) -> dict[str, object]:
	payload = json.dumps(
		{"action": action, "request": request}, sort_keys=True, separators=(",", ":")
	).encode("utf-8")
	if len(payload) > _MAX_NATIVE_CACHE_ACTION_BYTES:
		raise NativeToolCacheError("cache-action-input-too-large")
	command = [
		sys.executable,
		"-I",
		"-S",
		"-B",
		"-c",
		_NATIVE_CACHE_BODY,
		str(_MAX_NATIVE_CACHE_ACTION_BYTES),
		str(Path(__file__).resolve().parents[2]),
	]
	with operation.stage(f"native-cache.{action}", scope, process_required=True):
		code, output, _diagnostics = operation.run_process(
			command,
			root=operation.root,
			environment=dict(os.environ),
			timeout_seconds=operation.command_timeout_seconds,
			payload=payload,
			limit=_MAX_NATIVE_CACHE_ACTION_BYTES,
			check_execution=False,
		)
	if code != 0:
		raise NativeToolCacheError("cache-action-unavailable")
	try:
		result = json.loads(output.decode("utf-8"))
	except (UnicodeDecodeError, json.JSONDecodeError) as error:
		raise NativeToolCacheError("cache-action-unavailable") from error
	if not isinstance(result, dict):
		raise NativeToolCacheError("cache-action-unavailable")
	return result


def _prepare_source_workspace_with_operation(
	selection: NativeToolCacheSelection,
	snapshot_root: Path,
	operation: NativeToolCacheOperation,
) -> tuple[_SourceWorkspaceIdentity | None, str | None]:
	try:
		result = _run_native_cache_action(
			operation,
			"prepare-source",
			{
				"schema": 1,
				"selection": _selection_payload(selection),
				"snapshot_root": str(snapshot_root),
			},
			f"namespace={selection.namespace_id}",
		)
	except BaseException as error:
		_register_partial_source_cleanup(selection, operation)
		if isinstance(error, (EditError, OSError)):
			raise NativeToolCacheError("source-staging-unavailable") from error
		raise
	if result.get("status") == "fallback":
		_register_partial_source_cleanup(selection, operation)
		reason = result.get("reason")
		return (
			None,
			reason if isinstance(reason, str) and reason else "source-staging-unavailable",
		)
	if result.get("status") != "ready":
		_register_partial_source_cleanup(selection, operation)
		return (None, "source-staging-unavailable")
	try:
		expected = _identity_from_payload(result.get("expected"))
		operation.register_native_cache_cleanup(
			_source_cleanup_payload(selection, expected=expected)
		)
	except (NativeToolCacheError, ValueError):
		_register_partial_source_cleanup(selection, operation)
		return (None, "source-staging-unavailable")
	return (expected, None)
