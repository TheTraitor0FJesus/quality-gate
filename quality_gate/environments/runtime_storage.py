"""Linux runtime transactions. A single namespace epoch commits all component selections."""

from __future__ import annotations

import errno
import hashlib
import os
import re
import shutil
import stat
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from ..core.path_safety import is_symlink
from ..process.temp_workspace import (
	_clean_stale_workspace_entries,
	_create_run_directory,
	_remove_workspace,
)
from ..process.workspace_keys import (
	_rename_without_replacement,
	_same_file_identity,
	_signed_record,
	_valid_signed_record,
)
from ..process.workspace_reclaim import _run_directory_from_owner_record
from .distribution import DistributionError

_OWNER = "user.quality-gate.runtime"
_GENERATION = re.compile("env-[0-9a-f]{64}")


def _safe_path(path: Path) -> None:
	for part in (*reversed(path.parents), path):
		try:
			info = part.lstat()
		except FileNotFoundError:
			continue
		if is_symlink(info):
			raise OSError("unsafe runtime cache path")


def _read_record(root: Path) -> bytes:
	metadata = root / "runtime.json"
	_safe_path(metadata)
	if not stat.S_ISREG(metadata.stat().st_mode):
		raise OSError("invalid runtime metadata")
	return metadata.read_bytes()


def _inspection_digest(record: bytes, contents: str) -> str:
	# The stored digest cannot cover its own record. Bind the validated bytes for later uses.
	return hashlib.sha256(contents.encode() + record).hexdigest()


def _contents(root: Path) -> str:
	digest = hashlib.sha256()
	for directory, folders, names in os.walk(root, onerror=_raise_walk_error):
		folders.sort()
		for name in (*folders, *sorted(names)):
			path = Path(directory) / name
			info = path.lstat()
			if is_symlink(info):
				if path == root / "lib64" and os.readlink(path) == "lib":
					continue
				raise OSError("unsafe runtime entry")
			if stat.S_ISDIR(info.st_mode) or path == root / "runtime.json":
				continue
			if not stat.S_ISREG(info.st_mode):
				raise OSError("invalid runtime entry")
			digest.update(path.relative_to(root).as_posix().encode() + b"\0")
			digest.update(str(info.st_mode).encode())
			with path.open("rb") as stream:
				digest.update(hashlib.file_digest(stream, "sha256").digest())
	return digest.hexdigest()


def _raise_walk_error(error: OSError) -> None:
	raise error


@contextmanager
def _directory(path: Path, *, create: bool = False) -> Iterator[int]:
	fd = os.open("/", os.O_DIRECTORY)
	try:
		for name in path.absolute().parts[1:]:
			if name == "..":
				raise OSError("unsafe runtime path")
			if create:
				try:
					os.mkdir(name, mode=0o700, dir_fd=fd)
				except FileExistsError:
					pass
			child = os.open(name, os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
			os.close(fd)
			fd = child
		yield fd
	finally:
		os.close(fd)


def _verify(path: Path, fd: int) -> None:
	with _directory(path) as current:
		if not _same_file_identity(os.fstat(fd), os.fstat(current)):
			raise OSError("runtime directory replaced")


@contextmanager
def lease(path: Path, *, exclusive: bool = False, timeout: float = 0) -> Iterator[int]:
	"""The namespace directory itself is the crash-released cross-process lock."""
	import fcntl

	with _directory(path, create=exclusive) as fd:
		deadline = time.monotonic() + timeout
		mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
		while True:
			try:
				fcntl.flock(fd, mode | fcntl.LOCK_NB)
				break
			except BlockingIOError as error:
				if time.monotonic() >= deadline:
					raise DistributionError(
						"runtime storage locked; finish active users and retry"
					) from error
				time.sleep(0.05)
		_verify(path, fd)
		yield fd
		_verify(path, fd)


def _identity(path: Path, fd: int, parent_fd: int | None = None) -> dict[str, object]:
	info = os.fstat(fd)
	parent = os.stat("..", dir_fd=fd) if parent_fd is None else os.fstat(parent_fd)
	return {
		"runtime": str(path),
		"device": info.st_dev,
		"inode": info.st_ino,
		"parent": [parent.st_dev, parent.st_ino],
	}


def _write(path: Path, fd: int, epochs: list[str], *, parent_fd: int | None = None) -> None:
	record = _signed_record(_identity(path, fd, parent_fd) | {"epochs": epochs}, create_key=True)
	if not record:
		raise OSError("runtime ownership key unavailable")
	os.setxattr(fd, _OWNER, record)


def _epochs(path: Path, fd: int) -> list[str]:
	record = _valid_signed_record(os.getxattr(fd, _OWNER), readonly=True)
	epochs = record.pop("epochs", None) if record else None
	if (
		record != _identity(path, fd)
		or not isinstance(epochs, list)
		or not all(isinstance(item, str) and item for item in epochs)
	):
		raise OSError("ambiguous runtime ownership")
	return epochs


def _epoch(path: Path, fd: int) -> str:
	(epoch,) = _epochs(path, fd)
	return epoch


def published(path: Path) -> bool:
	with _directory(path.parent) as parent, _directory(path) as fd:
		return _epoch(path.parent, parent) in _epochs(path, fd)


def _remove(path: Path, parent: int, fd: int) -> None:
	"""Keep the signed inode until the last rmdir, including across interrupted cleanup."""
	_verify(path, fd)
	for name in os.listdir(fd):
		info = os.stat(name, dir_fd=fd, follow_symlinks=False)
		if stat.S_ISDIR(info.st_mode):
			shutil.rmtree(name, dir_fd=fd)
		else:
			os.unlink(name, dir_fd=fd)
	_verify(path, fd)
	os.rmdir(path.name, dir_fd=parent)


class RuntimeTransaction:
	"""Discard unfinished work before preparing any further replacement."""

	def __init__(self, path: Path, fd: int) -> None:
		self.path = path
		self.fd = fd
		try:
			self.epoch = _epoch(path, fd)
		except OSError as error:
			if error.errno != errno.ENODATA or self._names():
				raise
			self.epoch = os.urandom(16).hex()
			_write(path, fd, [self.epoch])
		self.current = self.recover()

	def _names(self) -> set[str]:
		return {name for name in os.listdir(self.fd) if _GENERATION.fullmatch(name)}

	def recover(self) -> set[Path]:
		current = set()
		_verify(self.path, self.fd)
		epoch = _epoch(self.path, self.fd)
		if _clean_stale_workspace_entries(self.path) or any(
			_run_directory_from_owner_record(self.path, entry) is not None
			for entry in self.path.iterdir()
		):
			raise OSError("runtime staging cleanup unavailable")
		for name in self._names():
			path = self.path / name
			with _directory(path) as fd:
				if epoch in _epochs(path, fd):
					current.add(path)
				else:
					_verify(self.path, self.fd)
					_remove(path, self.fd, fd)
		return current

	@contextmanager
	def workspace(self) -> Iterator[tuple[Path, int]]:
		_verify(self.path, self.fd)
		stage, lock, active, identity, owner = _create_run_directory(self.path)
		try:
			with _directory(stage) as parent:
				if not _same_file_identity(identity, os.fstat(parent)):
					raise OSError("runtime staging directory replaced")
				yield stage, parent
		finally:
			_remove_workspace(lock, stage, active, identity, owner)

	@contextmanager
	def create(self, target: Path) -> Iterator[None]:
		# Only the empty directory moves. Even before its first xattr it belongs to
		# a recoverable signed workspace, never to the public generation namespace.
		with self.workspace() as (stage, parent):
			os.mkdir(target.name, mode=0o700, dir_fd=parent)
			with _directory(stage / target.name) as pending:
				_write(target, pending, [], parent_fd=self.fd)
				_verify(self.path, self.fd)
				_rename_without_replacement(target.name, target.name, parent, self.fd)
				_verify(target, pending)
		with _directory(target) as fd:
			if _epochs(target, fd):
				raise OSError("unexpected runtime publication")
			yield
			_verify(target, fd)
			if _epochs(target, fd):
				raise OSError("unexpected runtime publication")

	def commit(self, selected: set[Path]) -> None:
		_verify(self.path, self.fd)
		if _epoch(self.path, self.fd) != self.epoch:
			raise OSError("runtime namespace changed during setup")
		if selected == self.current:
			if self.recover() != selected:
				raise OSError("runtime selection changed during setup")
			return
		# A retained environment belongs to both epochs until the atomic namespace switch.
		next_epoch = os.urandom(16).hex()
		for path in selected:
			with _directory(path) as fd:
				epochs = _epochs(path, fd)
				previous = [self.epoch] if self.epoch in epochs else []
				_write(path, fd, [*previous, next_epoch])
		_verify(self.path, self.fd)
		_write(self.path, self.fd, [next_epoch])
		if self.recover() != selected:
			raise OSError("runtime selection changed during setup")
