from __future__ import annotations

import json
import os
import shutil
import stat
from pathlib import Path
from typing import Literal

from ..core.path_safety import is_symlink
from .cache_model import (
	_EVICTION_OWNER_KIND,
	_EVICTION_OWNER_SUFFIX,
	_FILE_IDENTITY_COMPONENTS,
	_MARKER,
	_MAX_MARKER_BYTES,
	_OWNER,
	_SCHEMA,
	_SOURCE_FILE_MODE,
	NativeToolCacheError,
)


def _is_link(path: Path) -> bool:
	try:
		metadata = path.lstat()
	except FileNotFoundError:
		return False
	except OSError:
		return True
	return is_symlink(metadata)


def _absolute_lexical_path(path: Path) -> Path:
	"""Make a path absolute without resolving or collapsing filesystem components."""
	requested = path.expanduser()
	if requested.is_absolute():
		return requested
	return Path.cwd() / requested


def _directory_identity(path: Path) -> tuple[int, int] | None:
	try:
		metadata = path.lstat()
	except FileNotFoundError:
		return None
	except OSError as error:
		raise NativeToolCacheError("unsafe-source-path") from error
	if is_symlink(metadata) or not stat.S_ISDIR(metadata.st_mode):
		raise NativeToolCacheError("unsafe-source-path")
	return (metadata.st_dev, metadata.st_ino)


def _require_directory_identity(
	path: Path, expected: tuple[int, int] | None
) -> tuple[int, int] | None:
	actual = _directory_identity(path)
	if actual != expected:
		raise NativeToolCacheError("unsafe-source-path")
	return actual


def _cache_directory_identity(path: Path) -> tuple[int, int] | None:
	try:
		metadata = path.lstat()
	except FileNotFoundError:
		return None
	if is_symlink(metadata) or not stat.S_ISDIR(metadata.st_mode):
		raise NativeToolCacheError("unsafe-cache-path")
	return (metadata.st_dev, metadata.st_ino)


def _namespace_marker_identity(
	path: Path, namespace_id: str, tool: Literal["ruff", "mypy"] | None
) -> tuple[int, int]:
	marker = path / _MARKER
	try:
		metadata = marker.lstat()
	except FileNotFoundError as error:
		raise NativeToolCacheError("namespace-marker-missing") from error
	except OSError as error:
		raise NativeToolCacheError("namespace-marker-invalid") from error
	if is_symlink(metadata) or not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
		raise NativeToolCacheError("namespace-marker-foreign")
	marker_data = _read_bounded_json(marker)
	if (
		not isinstance(marker_data, dict)
		or marker_data.get("owner") != _OWNER
		or marker_data.get("schema") != _SCHEMA
		or (marker_data.get("namespace_id") != namespace_id)
		or (marker_data.get("tool") != tool)
		or (not isinstance(marker_data.get("last_used_ns"), int))
		or isinstance(marker_data.get("last_used_ns"), bool)
	):
		raise NativeToolCacheError("namespace-marker-foreign")
	return (metadata.st_dev, metadata.st_ino)


def _read_bounded_json(path: Path) -> object | None:
	try:
		with path.open("rb") as stream:
			payload = stream.read(_MAX_MARKER_BYTES + 1)
		if len(payload) > _MAX_MARKER_BYTES:
			return None
		value: object = json.loads(payload.decode("utf-8"))
		return value
	except (OSError, UnicodeError, json.JSONDecodeError, RecursionError):
		return None


def _json_identity(value: object) -> tuple[int, int] | None:
	if not isinstance(value, list) or len(value) != _FILE_IDENTITY_COMPONENTS:
		return None
	first, second = value
	if (
		not isinstance(first, int)
		or isinstance(first, bool)
		or (not isinstance(second, int))
		or isinstance(second, bool)
	):
		return None
	return (first, second)


def _eviction_owner_path(path: Path) -> Path:
	return path.with_name(path.name + _EVICTION_OWNER_SUFFIX)


def _read_eviction_owner(
	path: Path, *, tool: str, namespace_id: str
) -> tuple[tuple[int, int], tuple[int, int], tuple[int, int]] | None:
	owner_path = _eviction_owner_path(path)
	try:
		metadata = owner_path.lstat()
	except OSError:
		return None
	if is_symlink(metadata) or not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
		return None
	owner = _read_bounded_json(owner_path)
	if (
		not isinstance(owner, dict)
		or owner.get("owner") != _OWNER
		or owner.get("schema") != _SCHEMA
		or (owner.get("kind") != _EVICTION_OWNER_KIND)
		or (owner.get("tool") != tool)
		or (owner.get("namespace_id") != namespace_id)
	):
		return None
	directory_identity = _json_identity(owner.get("directory_identity"))
	marker_identity = _json_identity(owner.get("marker_identity"))
	if directory_identity is None or marker_identity is None:
		return None
	return (directory_identity, marker_identity, (metadata.st_dev, metadata.st_ino))


def _create_eviction_owner(
	path: Path,
	*,
	tool: str,
	namespace_id: str,
	directory_identity: tuple[int, int],
	marker_identity: tuple[int, int],
) -> tuple[tuple[int, int], tuple[int, int], tuple[int, int]] | None:
	existing = _read_eviction_owner(path, tool=tool, namespace_id=namespace_id)
	if existing is not None:
		return existing if existing[:2] == (directory_identity, marker_identity) else None
	owner_path = _eviction_owner_path(path)
	payload = json.dumps(
		{
			"owner": _OWNER,
			"schema": _SCHEMA,
			"kind": _EVICTION_OWNER_KIND,
			"tool": tool,
			"namespace_id": namespace_id,
			"directory_identity": directory_identity,
			"marker_identity": marker_identity,
		},
		sort_keys=True,
		separators=(",", ":"),
	).encode("utf-8")
	flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
	try:
		handle = os.open(owner_path, flags, _SOURCE_FILE_MODE)
	except FileExistsError:
		return _read_eviction_owner(path, tool=tool, namespace_id=namespace_id)
	with os.fdopen(handle, "wb") as stream:
		stream.write(payload)
		stream.flush()
		os.fsync(stream.fileno())
	created = _read_eviction_owner(path, tool=tool, namespace_id=namespace_id)
	if created is None or created[:2] != (directory_identity, marker_identity):
		return None
	return created


def _remove_eviction_owner(
	path: Path,
	*,
	tool: str,
	namespace_id: str,
	expected: tuple[tuple[int, int], tuple[int, int], tuple[int, int]],
) -> bool:
	owner_path = _eviction_owner_path(path)
	current = _read_eviction_owner(path, tool=tool, namespace_id=namespace_id)
	if current != expected:
		return False
	try:
		metadata = owner_path.lstat()
		if (
			is_symlink(metadata)
			or not stat.S_ISREG(metadata.st_mode)
			or metadata.st_nlink != 1
			or ((metadata.st_dev, metadata.st_ino) != expected[2])
		):
			return False
		owner_path.unlink()
	except OSError:
		return False
	return True


def _remove_eviction_payload(
	path: Path,
	*,
	namespace_id: str,
	tool: Literal["ruff", "mypy"],
	namespace_identity: tuple[int, int],
	marker_identity: tuple[int, int],
) -> bool:
	for child in tuple(path.iterdir()):
		if child.name == _MARKER:
			continue
		if (
			_cache_directory_identity(path) != namespace_identity
			or _namespace_marker_identity(path, namespace_id, tool) != marker_identity
		):
			return False
		metadata = child.lstat()
		if is_symlink(metadata) or not stat.S_ISDIR(metadata.st_mode):
			child.unlink()
		else:
			shutil.rmtree(child)
	if (
		_cache_directory_identity(path) != namespace_identity
		or _namespace_marker_identity(path, namespace_id, tool) != marker_identity
	):
		return False
	marker = path / _MARKER
	if any(child.name != _MARKER for child in path.iterdir()):
		return False
	marker.unlink()
	return (
		_cache_directory_identity(path) == namespace_identity and next(path.iterdir(), None) is None
	)
