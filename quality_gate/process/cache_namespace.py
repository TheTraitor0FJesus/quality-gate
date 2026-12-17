from __future__ import annotations

import json
import math
import os
import stat
import time
from pathlib import Path
from typing import Literal

from ..core.path_safety import is_symlink
from .cache_model import (
	_CACHE_DIRECTORY,
	_EVICTION_TOKEN_HEX_LENGTH,
	_LEASE_TIMEOUT_SECONDS,
	_LOCK_DIRECTORY,
	_MAINTENANCE_TIMEOUT_SECONDS,
	_MARKER,
	_MAX_SCANNED_NAMESPACES,
	_OWNER,
	_SCHEMA,
	_SHA256_HEX_LENGTH,
	NativeToolCacheError,
	NativeToolCacheIdentity,
)
from .cache_storage import (
	_absolute_lexical_path,
	_cache_directory_identity,
	_create_eviction_owner,
	_is_link,
	_namespace_marker_identity,
	_read_bounded_json,
	_remove_eviction_owner,
	_remove_eviction_payload,
)
from .file_lock import open_locked_file, unlock_file


class CacheNamespace:
	def __init__(
		self,
		cache_root: Path,
		*,
		lease_timeout_seconds: float = _LEASE_TIMEOUT_SECONDS,
		maintenance_timeout_seconds: float = _MAINTENANCE_TIMEOUT_SECONDS,
	) -> None:
		if not math.isfinite(lease_timeout_seconds) or lease_timeout_seconds < 0:
			raise ValueError("lease timeout must be a finite nonnegative number")
		if not math.isfinite(maintenance_timeout_seconds) or maintenance_timeout_seconds < 0:
			raise ValueError("maintenance timeout must be a finite nonnegative number")
		self.root = _absolute_lexical_path(cache_root)
		self.lease_timeout_seconds = lease_timeout_seconds
		self.maintenance_timeout_seconds = maintenance_timeout_seconds

	def namespace_path(self, identity: NativeToolCacheIdentity) -> Path:
		"""Return the stable, non-repository path selected by this identity."""
		return (
			self.root
			/ _CACHE_DIRECTORY
			/ identity.tool
			/ identity.repository_key
			/ identity.namespace_id
		)

	def _cache_root(self) -> Path:
		return self.root / _CACHE_DIRECTORY

	def _repository_tool_root(self, identity: NativeToolCacheIdentity) -> Path:
		return self._cache_root() / identity.tool / identity.repository_key

	def _lock_path(
		self,
		identity: NativeToolCacheIdentity,
		*,
		namespace_id: str | None = None,
	) -> Path:
		selected_namespace = identity.namespace_id if namespace_id is None else namespace_id
		return (
			self._cache_root()
			/ _LOCK_DIRECTORY
			/ identity.tool
			/ identity.repository_key[:2]
			/ f"{selected_namespace[:2]}.lock"
		)

	def _ensure_directory(self, path: Path) -> None:
		try:
			relative = path.relative_to(self.root)
		except ValueError as error:
			raise NativeToolCacheError("unsafe-cache-path") from error
		root_chain = [*reversed(self.root.parents), self.root]
		for current in root_chain:
			if _is_link(current):
				raise NativeToolCacheError("unsafe-cache-path")
			try:
				metadata = current.lstat()
			except FileNotFoundError:
				current.mkdir()
				metadata = current.lstat()
			if _is_link(current) or not stat.S_ISDIR(metadata.st_mode):
				raise NativeToolCacheError("unsafe-cache-path")
		for part in relative.parts:
			current = current / part
			if _is_link(current):
				raise NativeToolCacheError("unsafe-cache-path")
			current.mkdir(exist_ok=True)
			if _is_link(current) or not current.is_dir():
				raise NativeToolCacheError("unsafe-cache-path")

	def _marker_data(
		self, identity: NativeToolCacheIdentity, *, last_used_ns: int
	) -> dict[str, object]:
		return {
			"owner": _OWNER,
			"schema": _SCHEMA,
			"namespace_id": identity.namespace_id,
			"tool": identity.tool,
			"last_used_ns": last_used_ns,
		}

	def _read_marker(
		self, path: Path, *, tool: str, namespace_id: str
	) -> tuple[dict[str, object] | None, str | None]:
		marker = path / _MARKER
		if _is_link(marker) or not marker.is_file():
			return (None, "namespace-marker-missing")
		marker_data = _read_bounded_json(marker)
		if not isinstance(marker_data, dict):
			return (None, "namespace-marker-invalid")
		if (
			marker_data.get("owner") != _OWNER
			or marker_data.get("schema") != _SCHEMA
			or marker_data.get("tool") != tool
			or (marker_data.get("namespace_id") != namespace_id)
			or (not isinstance(marker_data.get("last_used_ns"), int))
			or isinstance(marker_data.get("last_used_ns"), bool)
		):
			return (None, "namespace-marker-foreign")
		return (marker_data, None)

	@staticmethod
	def _remove_incomplete_marker_temporary(
		path: Path, expected_namespace: tuple[int, int]
	) -> bool:
		try:
			entries = tuple(path.iterdir())
			if len(entries) != 1:
				return False
			temporary = entries[0]
			prefix = f".{_MARKER}."
			if not temporary.name.startswith(prefix) or not temporary.name.endswith(".tmp"):
				return False
			process_id = temporary.name[len(prefix) : -len(".tmp")]
			if not process_id or not all(character in "0123456789" for character in process_id):
				return False
			metadata = temporary.lstat()
			if (
				is_symlink(metadata)
				or not stat.S_ISREG(metadata.st_mode)
				or metadata.st_nlink != 1
				or (_cache_directory_identity(path) != expected_namespace)
			):
				return False
			temporary.unlink()
			return _cache_directory_identity(path) == expected_namespace and (
				not tuple(path.iterdir())
			)
		except OSError:
			return False

	def _write_marker(self, path: Path, identity: NativeToolCacheIdentity) -> None:
		marker = path / _MARKER
		if _is_link(marker):
			raise NativeToolCacheError("namespace-marker-foreign")
		temporary = path / f".{_MARKER}.{os.getpid()}.tmp"
		created = False
		try:
			with temporary.open("x", encoding="utf-8", newline="\n") as stream:
				created = True
				json.dump(
					self._marker_data(identity, last_used_ns=time.time_ns()),
					stream,
					sort_keys=True,
					separators=(",", ":"),
				)
				stream.write("\n")
			os.replace(temporary, marker)
		except OSError as error:
			if created:
				try:
					temporary.unlink()
				except OSError:
					pass
			raise NativeToolCacheError("storage-unavailable") from error

	def _entries(self, repository_tool_root: Path) -> tuple[list[Path], bool]:
		if _is_link(repository_tool_root):
			raise NativeToolCacheError("unsafe-cache-path")
		if not repository_tool_root.exists():
			return ([], False)
		if not repository_tool_root.is_dir():
			raise NativeToolCacheError("unsafe-cache-path")
		entries: list[Path] = []
		with os.scandir(repository_tool_root) as iterator:
			for item in iterator:
				path = Path(item.path)
				try:
					if _is_link(path) or item.is_dir(follow_symlinks=False):
						entries.append(path)
				except OSError:
					entries.append(path)
				if len(entries) > _MAX_SCANNED_NAMESPACES:
					return (entries, True)
		return (entries, False)

	def _try_evict(self, path: Path, identity: NativeToolCacheIdentity) -> bool:
		if _is_link(path) or not path.is_dir():
			return False
		namespace_id = path.name
		marker, _reason = self._read_marker(path, tool=identity.tool, namespace_id=namespace_id)
		if marker is None:
			return False
		lock_path = self._lock_path(identity, namespace_id=namespace_id)
		self._ensure_directory(lock_path.parent)
		handle = open_locked_file(lock_path, blocking=False)
		if handle is None:
			return False
		try:
			namespace_identity = _cache_directory_identity(path)
			marker_identity = _namespace_marker_identity(path, namespace_id, identity.tool)
			marker, _reason = self._read_marker(path, tool=identity.tool, namespace_id=namespace_id)
			if marker is None or namespace_identity is None:
				return False
			if (
				_cache_directory_identity(path) != namespace_identity
				or _namespace_marker_identity(path, namespace_id, identity.tool) != marker_identity
			):
				return False
			eviction_path = self._quarantine_namespace(
				path, namespace_id, identity.tool, namespace_identity, marker_identity
			)
			if eviction_path is None:
				return False
			if not self._remove_evicted_namespace(
				eviction_path, namespace_id, identity.tool, namespace_identity, marker_identity
			):
				self._restore_owned_eviction(
					path, eviction_path, namespace_id, identity.tool, marker_identity
				)
				return False
			return True
		except OSError:
			return False
		finally:
			unlock_file(handle)

	def _restore_owned_eviction(
		self,
		path: Path,
		eviction_path: Path,
		namespace_id: str,
		tool: Literal["ruff", "mypy"],
		marker_identity: tuple[int, int],
	) -> None:
		try:
			if _namespace_marker_identity(eviction_path, namespace_id, tool) == marker_identity:
				self._restore_eviction_path(path, eviction_path)
		except NativeToolCacheError:
			return

	@staticmethod
	def _eviction_namespace_id(path: Path) -> str | None:
		prefix = ".evict-"
		if not path.name.startswith(prefix):
			return None
		namespace_id, separator, token = path.name[len(prefix) :].partition("-")
		if (
			separator != "-"
			or len(namespace_id) != _SHA256_HEX_LENGTH
			or any(character not in "0123456789abcdef" for character in namespace_id)
			or (len(token) != _EVICTION_TOKEN_HEX_LENGTH)
			or any(character not in "0123456789abcdef" for character in token)
		):
			return None
		return namespace_id

	@staticmethod
	def _new_eviction_path(path: Path, namespace_id: str) -> Path | None:
		for _attempt in range(8):
			token = os.urandom(16).hex()
			candidate = path.parent / f".evict-{namespace_id}-{token}"
			try:
				candidate.lstat()
			except FileNotFoundError:
				return candidate
		return None

	def _quarantine_namespace(
		self,
		path: Path,
		namespace_id: str,
		tool: Literal["ruff", "mypy"],
		namespace_identity: tuple[int, int],
		marker_identity: tuple[int, int],
	) -> Path | None:
		eviction_path = self._new_eviction_path(path, namespace_id)
		if eviction_path is None:
			return None
		os.rename(path, eviction_path)
		try:
			if (
				_cache_directory_identity(eviction_path) != namespace_identity
				or _namespace_marker_identity(eviction_path, namespace_id, tool) != marker_identity
			):
				self._restore_eviction_path(path, eviction_path)
				return None
		except OSError:
			self._restore_eviction_path(path, eviction_path)
			return None
		return eviction_path

	def _remove_evicted_namespace(
		self,
		path: Path,
		namespace_id: str,
		tool: Literal["ruff", "mypy"],
		namespace_identity: tuple[int, int],
		marker_identity: tuple[int, int],
	) -> bool:
		try:
			owner = _create_eviction_owner(
				path,
				tool=tool,
				namespace_id=namespace_id,
				directory_identity=namespace_identity,
				marker_identity=marker_identity,
			)
			if owner is None or owner[:2] != (namespace_identity, marker_identity):
				return False
			if not _remove_eviction_payload(
				path,
				namespace_id=namespace_id,
				tool=tool,
				namespace_identity=namespace_identity,
				marker_identity=marker_identity,
			):
				return False
			path.rmdir()
			_remove_eviction_owner(path, tool=tool, namespace_id=namespace_id, expected=owner)
			return True
		except OSError:
			return False

	@staticmethod
	def _restore_eviction_path(path: Path, eviction_path: Path) -> None:
		try:
			path.lstat()
		except FileNotFoundError:
			pass
		except OSError:
			return
		else:
			return
		try:
			os.rename(eviction_path, path)
		except OSError:
			pass
