"""Bind preparation writes and cleanup to the opened parent directory."""

from __future__ import annotations

import os
import stat
import sys
import tempfile
import uuid
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path

from .path_safety import is_link_or_reparse
from .publication import PublicationError


@contextmanager
def held_directory(path: Path) -> Iterator[int | None]:
	if sys.platform == "win32":
		from ctypes import wintypes

		from .workspace_windows import _windows_error, _windows_file_identity, _windows_security_api

		api, _ = _windows_security_api()
		with ExitStack() as stack:
			cursor = Path(path.anchor)
			for part in ("", *path.parts[1:]):
				cursor /= part
				before = cursor.lstat()
				if is_link_or_reparse(before) or not stat.S_ISDIR(before.st_mode):
					raise PublicationError("unsafe preparation parent directory")
				# Deny delete sharing so an opened ancestor cannot be renamed into a junction.
				handle = api.CreateFileW(str(cursor), 0x80000000, 0x3, None, 3, 0x2200000, None)
				if handle == wintypes.HANDLE(-1).value:
					raise _windows_error()
				stack.callback(api.CloseHandle, handle)
				legacy, modern, attributes = _windows_file_identity(handle, api)
				if (
					(before.st_dev, before.st_ino) not in {legacy, modern}
					or attributes & 0x400
					or not attributes & 0x10
				):
					raise PublicationError("preparation parent identity changed")
			yield None
		return
	with ExitStack() as stack:
		flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
		descriptor = os.open(path.anchor, flags)
		stack.callback(os.close, descriptor)
		for part in path.parts[1:]:
			descriptor = os.open(part, flags, dir_fd=descriptor)
			stack.callback(os.close, descriptor)
		yield descriptor


def _link(source: str, target: str, parent: int | None) -> None:
	os.link(source, target, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)


def _name(path: Path, parent: int | None) -> str:
	return str(path) if parent is None else path.name


@contextmanager
def _claim(
	path: Path, parent: int | None, expected: bytes, identity: os.stat_result
) -> Iterator[None]:
	"""Move the actual entry aside before validating it. Never overwrite a new arrival."""
	name = _name(path, parent)
	saved = _name(path.with_name(".release-held-" + uuid.uuid4().hex), parent)
	os.replace(name, saved, src_dir_fd=parent, dst_dir_fd=parent)
	try:
		info = os.stat(saved, dir_fd=parent, follow_symlinks=False)
		if not os.path.samestat(info, identity) or not stat.S_ISREG(info.st_mode):
			raise PublicationError(f"concurrent replacement of {path.name}")
		fd = os.open(saved, os.O_RDONLY | getattr(os, "O_BINARY", 0), dir_fd=parent)
		with os.fdopen(fd, "rb") as stream:
			if (
				not os.path.samestat(os.fstat(fd), identity)
				or stream.read(len(expected) + 1) != expected
			):
				raise PublicationError(f"concurrent edit in {path.name}")
		yield
	except BaseException:
		try:
			_link(saved, name, parent)
		except OSError as error:
			raise PublicationError(
				f"preserve both {path} and {saved} and reconcile manually"
			) from error
		os.unlink(saved, dir_fd=parent)
		raise
	os.unlink(saved, dir_fd=parent)


def remove_owned(path: Path, parent: int | None, content: bytes, identity: os.stat_result) -> None:
	with _claim(path, parent, content, identity):
		pass


def replace(
	path: Path, content: bytes, mode: int, expected: tuple[bytes, os.stat_result] | None = None
) -> None:
	"""Stage and replace through one held parent, including failure cleanup."""
	with held_directory(path.parent) as parent:
		write_at(path, parent, content, mode, expected)


def write_at(
	path: Path,
	parent: int | None,
	content: bytes,
	mode: int,
	expected: tuple[bytes, os.stat_result] | None = None,
) -> None:
	if sys.platform == "win32":
		descriptor, staged = tempfile.mkstemp(prefix=".release-prepare-", dir=path.parent)
	else:
		staged = ".release-prepare-" + uuid.uuid4().hex
		descriptor = os.open(
			staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent
		)
	try:
		with os.fdopen(descriptor, "wb") as stream:
			stream.write(content)
			stream.flush()
			if sys.platform == "win32":
				os.chmod(staged, stat.S_IMODE(mode))
			else:
				os.fchmod(stream.fileno(), stat.S_IMODE(mode))
			os.fsync(stream.fileno())
		name = _name(path, parent)
		if expected is None:
			_link(staged, name, parent)
		else:
			with _claim(path, parent, *expected):
				_link(staged, name, parent)
		if parent is not None:
			os.fsync(parent)
	finally:
		os.unlink(staged, dir_fd=parent)


def read_at(path: Path, parent: int | None, limit: int) -> tuple[bytes, os.stat_result]:
	name = _name(path, parent)
	info = os.stat(name, dir_fd=parent, follow_symlinks=False)
	if is_link_or_reparse(info) or not stat.S_ISREG(info.st_mode) or info.st_size > limit:
		raise PublicationError(f"unsafe or oversized preparation state: {path}")
	flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
	with os.fdopen(os.open(name, flags, dir_fd=parent), "rb") as stream:
		if not os.path.samestat(info, os.fstat(stream.fileno())):
			raise PublicationError(f"preparation state replaced: {path}")
		data = stream.read(limit + 1)
		if len(data) > limit:
			raise PublicationError(f"oversized preparation state: {path}")
		return data, info


def retain_original(path: Path, state: Path, parent: int | None, identity: os.stat_result) -> Path:
	"""Keep the inode reachable even when an existing writer finishes after readback."""
	backup = state / ("release-original-" + uuid.uuid4().hex + "-" + path.name[:48])
	with held_directory(path.parent) as source:
		os.link(
			_name(path, source),
			_name(backup, parent),
			src_dir_fd=source,
			dst_dir_fd=parent,
			follow_symlinks=False,
		)
	info = os.stat(_name(backup, parent), dir_fd=parent, follow_symlinks=False)
	if not os.path.samestat(identity, info):
		raise PublicationError(f"concurrent replacement of {path}; inspect {backup}")
	if parent is not None:
		os.fsync(parent)
	return backup
