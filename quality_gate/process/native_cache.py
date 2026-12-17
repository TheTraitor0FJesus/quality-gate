from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import fields, replace
from pathlib import Path
from typing import Any, BinaryIO, cast

from ..core.evidence_identity import EngineIdentity
from .cache_maintenance import CacheMaintenance
from .cache_model import (
	_MAINTENANCE_LOCK,
	_SOURCE_DIRECTORY,
	_SOURCE_OWNER_DIRECTORY,
	_SOURCE_PARENT_OWNER_DIRECTORY,
	_SOURCE_ROOT,
	NativeToolCacheOperation,
)
from .cache_model import NativeToolCacheError as NativeToolCacheError
from .cache_model import NativeToolCacheIdentity as NativeToolCacheIdentity
from .cache_model import NativeToolCacheSelection as NativeToolCacheSelection
from .cache_protocol import (
	_identity_from_payload,
	_identity_payload,
	_prepare_source_workspace_with_operation,
	_register_partial_source_cleanup,
	_selection_from_payload,
	_source_paths,
)
from .cache_source import (
	_prepare_source_workspace,
	_remove_new_empty_source_parent,
	_remove_owned_source_workspace,
	_validate_source_workspace_ownership,
)
from .cache_storage import _is_link
from .file_lock import FileLockUnavailableError, locked_file, open_locked_file, unlock_file


def prepare_native_source_workspace_request(payload: object) -> dict[str, object]:
	"""Create one validated stable source tree in a supervised operation child."""
	if (
		not isinstance(payload, dict)
		or set(payload)
		!= {
			"schema",
			"selection",
			"snapshot_root",
		}
		or payload["schema"] != 1
	):
		raise NativeToolCacheError("unsafe-source-path")
	selection = _selection_from_payload(payload["selection"])
	snapshot_root = payload["snapshot_root"]
	if not isinstance(snapshot_root, str) or not Path(snapshot_root).is_absolute():
		raise NativeToolCacheError("unsafe-source-path")
	stage_parent, stable_root, owner_marker, parent_owner_marker = _source_paths(selection)
	try:
		identity = _prepare_source_workspace(
			selection,
			Path(snapshot_root),
			stage_parent,
			stable_root,
			owner_marker,
			parent_owner_marker,
		)
	except NativeToolCacheError as error:
		return {"status": "fallback", "reason": error.reason}
	return {"status": "ready", "expected": _identity_payload(identity)}


def cleanup_native_cache_source_workspace(payload: object) -> None:
	"""Remove only a native source tree still matching its registered ownership."""
	if (
		not isinstance(payload, dict)
		or set(payload)
		!= {
			"schema",
			"selection",
			"expected",
		}
		or payload["schema"] != 1
	):
		raise NativeToolCacheError("unsafe-source-path")
	selection = _selection_from_payload(payload["selection"])
	stage_parent, stable_root, owner_marker, parent_owner_marker = _source_paths(selection)
	if not stage_parent.exists() and not stage_parent.is_symlink():
		return
	expected_value = payload["expected"]
	if expected_value is None:
		identity = _validate_source_workspace_ownership(
			selection, stage_parent, stable_root, owner_marker, parent_owner_marker
		)
	else:
		identity = _identity_from_payload(expected_value)
	if identity.owner_marker is None and identity.stable_root is None:
		_remove_new_empty_source_parent(
			selection,
			stage_parent,
			identity.stage_parent,
			parent_owner_marker,
			identity.parent_owner_marker,
		)
		if stage_parent.exists() or stage_parent.is_symlink():
			raise NativeToolCacheError("source-cleanup-unavailable")
	else:
		_remove_owned_source_workspace(
			selection,
			stage_parent,
			stable_root,
			owner_marker,
			parent_owner_marker,
			expected=identity,
		)
	if (
		stable_root.exists()
		or stable_root.is_symlink()
		or owner_marker.exists()
		or owner_marker.is_symlink()
	):
		raise NativeToolCacheError("source-cleanup-unavailable")


@contextmanager
def _operation_native_source_workspace(
	selection: NativeToolCacheSelection,
	snapshot_root: Path,
	private_cache_path: Path,
	operation: NativeToolCacheOperation,
) -> Iterator[tuple[NativeToolCacheSelection, Path]]:
	expected, fallback_reason = _prepare_source_workspace_with_operation(
		selection, snapshot_root, operation
	)
	if expected is None:
		yield (
			replace(
				selection,
				path=private_cache_path,
				storage="private",
				fallback_reason=fallback_reason or "source-staging-unavailable",
			),
			snapshot_root,
		)
		return
	try:
		yield selection, selection.path / _SOURCE_DIRECTORY / _SOURCE_ROOT
	except BaseException:
		_register_partial_source_cleanup(selection, operation)
		raise


@contextmanager
def native_tool_source_workspace(
	selection: NativeToolCacheSelection,
	snapshot_root: Path,
	private_cache_path: Path,
	*,
	operation: NativeToolCacheOperation | None = None,
) -> Iterator[tuple[NativeToolCacheSelection, Path]]:
	"""Run a persistent native cache against a stable, disposable source root."""
	if selection.storage == "private":
		yield selection, snapshot_root
		return
	if operation is not None:
		with _operation_native_source_workspace(
			selection, snapshot_root, private_cache_path, operation
		) as workspace:
			yield workspace
		return

	stage_parent = selection.path / _SOURCE_DIRECTORY
	stable_root = stage_parent / _SOURCE_ROOT
	owner_marker = stage_parent / _SOURCE_OWNER_DIRECTORY
	parent_owner_marker = stage_parent / _SOURCE_PARENT_OWNER_DIRECTORY
	try:
		ownership = _prepare_source_workspace(
			selection,
			snapshot_root,
			stage_parent,
			stable_root,
			owner_marker,
			parent_owner_marker,
		)
	except NativeToolCacheError as error:
		fallback = replace(
			selection,
			path=private_cache_path,
			storage="private",
			fallback_reason=error.reason,
		)
		yield fallback, snapshot_root
		return

	body_error: BaseException | None = None
	try:
		yield selection, stable_root
	except BaseException as error:
		body_error = error
		raise
	finally:
		try:
			_remove_owned_source_workspace(
				selection,
				stage_parent,
				stable_root,
				owner_marker,
				parent_owner_marker,
				expected=ownership,
			)
		except NativeToolCacheError as error:
			if body_error is None and error.reason != "source-cleanup-unavailable":
				raise
		except OSError as error:
			if body_error is None:
				raise NativeToolCacheError("source-cleanup-unavailable") from error


class NativeToolCache(CacheMaintenance):
	def _acquire(
		self,
		identity: NativeToolCacheIdentity,
		*,
		operation: NativeToolCacheOperation | None = None,
	) -> tuple[Path, BinaryIO, tuple[int, int], tuple[int, int]]:
		if not self.root.is_absolute():
			raise NativeToolCacheError("unsafe-cache-path")
		cache_root = self._cache_root()
		self._ensure_directory(cache_root)
		repository_tool_root = self._repository_tool_root(identity)
		self._ensure_directory(repository_tool_root)
		maintenance_lock = cache_root / _MAINTENANCE_LOCK
		try:
			with locked_file(
				maintenance_lock,
				timeout_seconds=self.maintenance_timeout_seconds
				if operation is None
				else operation.remaining(self.maintenance_timeout_seconds),
			):
				path = self.namespace_path(identity)
				if _is_link(path):
					raise NativeToolCacheError("unsafe-cache-path")
				exists = path.exists()
				if not self._prune_for_lease(
					identity,
					exclude_namespace=identity.namespace_id if exists else None,
					needs_slot=not exists,
					operation=operation,
				):
					raise NativeToolCacheError("capacity-limit")
				lease_path = self._lock_path(identity)
				self._ensure_directory(lease_path.parent)
				handle = self._open_lease_lock(lease_path, operation=operation)
				try:
					namespace_identity, marker_identity = self._prepare_namespace_for_lease(
						path, identity, operation
					)
					return (path, handle, namespace_identity, marker_identity)
				except BaseException:
					try:
						unlock_file(handle)
					except OSError:
						pass
					raise
		except FileLockUnavailableError as error:
			raise NativeToolCacheError("lock-busy") from error

	def _open_lease_lock(
		self,
		path: Path,
		*,
		operation: NativeToolCacheOperation | None = None,
	) -> BinaryIO:
		deadline = time.monotonic() + self.lease_timeout_seconds
		while True:
			if operation is not None:
				operation.remaining()
			handle = open_locked_file(path, blocking=False)
			if handle is not None:
				return handle
			remaining = deadline - time.monotonic()
			if operation is not None:
				remaining = operation.remaining(remaining)
			if remaining <= 0:
				raise NativeToolCacheError("lock-busy")
			time.sleep(min(0.025, remaining))

	@contextmanager
	def lease(
		self,
		identity: NativeToolCacheIdentity,
		private_path: Path,
		*,
		operation: NativeToolCacheOperation | None = None,
	) -> Iterator[NativeToolCacheSelection]:
		"""Hold a compatible cache lease across one real native tool invocation."""
		started = time.monotonic()
		handle: BinaryIO | None = None
		lookup = (
			nullcontext()
			if operation is None
			else operation.stage(
				f"native-cache.{identity.tool}.lookup", f"native {identity.tool} cache selection"
			)
		)
		try:
			with lookup:
				try:
					path, handle, path_identity, marker_identity = self._acquire(
						identity, operation=operation
					)
				except OSError as error:
					selection = NativeToolCacheSelection(
						identity.namespace_id,
						private_path,
						"private",
						error.reason
						if isinstance(error, NativeToolCacheError)
						else "storage-unavailable",
						(time.monotonic() - started) * 1000,
					)
				else:
					selection = NativeToolCacheSelection(
						identity.namespace_id,
						path,
						"persistent",
						None,
						(time.monotonic() - started) * 1000,
						_tool=identity.tool,
						_path_identity=path_identity,
						_marker_identity=marker_identity,
					)
				if operation is not None:
					operation.record_native_cache_selection(selection)
			yield selection
		finally:
			if handle is not None:
				if operation is None:
					try:
						unlock_file(handle)
					except OSError:
						pass
				else:
					lease_handle = handle
					operation.defer_release(lambda: unlock_file(lease_handle))


def execute_native_cache_request(payload: object) -> dict[str, object]:
	"""Execute one bounded cache action under the caller-held maintenance/namespace lease."""
	if not isinstance(payload, dict) or set(payload) != {"action", "request"}:
		raise NativeToolCacheError("unsafe-cache-action")
	if payload["action"] == "prepare-source":
		return prepare_native_source_workspace_request(payload["request"])
	if payload["action"] == "prune":
		return _prune_native_cache_request(payload["request"])
	if payload["action"] == "prepare-namespace":
		return _prepare_namespace_request(payload["request"])
	return {"status": "fallback", "reason": "unsupported-cache-action"}


def _cache_identity_from_request(value: object) -> NativeToolCacheIdentity:
	if not isinstance(value, dict) or set(value) != {
		item.name for item in fields(NativeToolCacheIdentity)
	}:
		raise NativeToolCacheError("unsafe-cache-action")
	decoded = dict(value)
	sequence_fields = {"effective_options", "import_roots"}
	engine = decoded["engine"]
	if (
		not isinstance(engine, dict)
		or set(engine) != {"form", "version", "digest"}
		or not all(isinstance(item, str) for item in engine.values())
	):
		raise NativeToolCacheError("unsafe-cache-action")
	try:
		decoded["engine"] = EngineIdentity(**engine)
	except (TypeError, ValueError) as error:
		raise NativeToolCacheError("unsafe-cache-action") from error
	for name in sequence_fields:
		items = decoded[name]
		if not isinstance(items, list) or not all(isinstance(item, str) for item in items):
			raise NativeToolCacheError("unsafe-cache-action")
		decoded[name] = tuple(items)
	if any(
		(
			not isinstance(item, str)
			for name, item in decoded.items()
			if name not in sequence_fields and name != "engine"
		)
	):
		raise NativeToolCacheError("unsafe-cache-action")
	if decoded["tool"] not in {"ruff", "mypy"}:
		raise NativeToolCacheError("unsafe-cache-action")
	return NativeToolCacheIdentity(**cast(dict[str, Any], decoded))


def _prune_native_cache_request(value: object) -> dict[str, object]:
	if (
		not isinstance(value, dict)
		or set(value) != {"schema", "cache_root", "identity", "exclude_namespace", "needs_slot"}
		or value["schema"] != 1
		or (not isinstance(value["cache_root"], str))
		or (not Path(value["cache_root"]).is_absolute())
		or (not isinstance(value["needs_slot"], bool))
	):
		raise NativeToolCacheError("unsafe-cache-action")
	identity = _cache_identity_from_request(value["identity"])
	exclude = value["exclude_namespace"]
	if exclude is not None and exclude != identity.namespace_id:
		raise NativeToolCacheError("unsafe-cache-action")
	cache = NativeToolCache(Path(value["cache_root"]))
	cache._ensure_directory(cache._cache_root())
	cache._ensure_directory(cache._repository_tool_root(identity))
	available = cache._prune(identity, exclude_namespace=exclude, needs_slot=value["needs_slot"])
	return {"status": "ready", "space_available": available}


def _prepare_namespace_request(value: object) -> dict[str, object]:
	if (
		not isinstance(value, dict)
		or set(value) != {"schema", "cache_root", "identity"}
		or value["schema"] != 1
		or (not isinstance(value["cache_root"], str))
		or (not Path(value["cache_root"]).is_absolute())
	):
		raise NativeToolCacheError("unsafe-cache-action")
	identity = _cache_identity_from_request(value["identity"])
	cache = NativeToolCache(Path(value["cache_root"]))
	cache._ensure_directory(cache._cache_root())
	cache._ensure_directory(cache._repository_tool_root(identity))
	namespace, marker = cache._prepare_namespace(cache.namespace_path(identity), identity)
	return {"status": "ready", "namespace": namespace, "marker": marker}
