from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path

from .cache_model import (
	_SOURCE_DIRECTORY_MODE,
	_SOURCE_DIRECTORY_MTIME_NS,
	_SOURCE_FILE_MODE,
	_SOURCE_READ_ONLY_DIRECTORY_MODE,
	_SOURCE_READ_ONLY_FILE_MODE,
	NativeToolCacheError,
)
from .cache_storage import _directory_identity, _is_link


def _stable_source_mtime_ns(content_digest: bytes) -> int:
	"""Give equal source bytes stable metadata for Ruff's timestamp-based entries."""
	return int.from_bytes(content_digest[:8], "big") & (1 << 63) - 1


def _copy_source_file(source: str, destination: str) -> str:
	source_path = Path(source)
	destination_path = Path(destination)
	digest = hashlib.sha256()
	try:
		with (
			source_path.open("rb") as input_stream,
			os.fdopen(
				os.open(
					destination_path,
					os.O_WRONLY | os.O_CREAT | os.O_EXCL,
					_SOURCE_FILE_MODE,
				),
				"wb",
			) as output_stream,
		):
			while block := input_stream.read(1024 * 1024):
				digest.update(block)
				output_stream.write(block)
		os.chmod(destination_path, _SOURCE_FILE_MODE)
		mtime_ns = _stable_source_mtime_ns(digest.digest())
		os.utime(destination_path, ns=(mtime_ns, mtime_ns))
	except OSError as error:
		raise NativeToolCacheError("source-staging-unavailable") from error
	return destination


def _make_writable(path: Path) -> None:
	try:
		children = sorted(path.rglob("*"), key=lambda child: len(child.parts))
		for child in children:
			if _is_link(child):
				continue
			os.chmod(child, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
		os.chmod(path, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
	except OSError as error:
		raise NativeToolCacheError("source-cleanup-unavailable") from error


def _make_read_only(path: Path) -> None:
	try:
		children = sorted(path.rglob("*"), key=lambda child: len(child.parts), reverse=True)
		for child in children:
			if _is_link(child):
				continue
			mode = (
				_SOURCE_READ_ONLY_DIRECTORY_MODE if child.is_dir() else _SOURCE_READ_ONLY_FILE_MODE
			)
			os.chmod(child, mode)
		os.chmod(path, _SOURCE_READ_ONLY_DIRECTORY_MODE)
	except OSError as error:
		raise NativeToolCacheError("source-staging-unavailable") from error


def _copy_directory_contents(source_root: Path, destination_root: Path) -> None:
	try:
		with os.scandir(source_root) as iterator:
			entries = sorted(iterator, key=lambda entry: entry.name)
	except OSError as error:
		raise NativeToolCacheError("source-staging-unavailable") from error
	for entry in entries:
		source = Path(entry.path)
		destination = destination_root / entry.name
		try:
			if source.is_symlink():
				os.symlink(os.readlink(source), destination, target_is_directory=source.is_dir())
			elif _is_link(source):
				raise NativeToolCacheError("unsafe-source-path")
			elif source.is_dir():
				destination.mkdir(mode=_SOURCE_DIRECTORY_MODE)
				os.chmod(destination, _SOURCE_DIRECTORY_MODE)
				_copy_directory_contents(source, destination)
				os.utime(
					destination,
					ns=(_SOURCE_DIRECTORY_MTIME_NS, _SOURCE_DIRECTORY_MTIME_NS),
				)
			elif source.is_file():
				_copy_source_file(str(source), str(destination))
			else:
				raise NativeToolCacheError("source-staging-unavailable")
		except NativeToolCacheError:
			raise
		except (OSError, RuntimeError, ValueError) as error:
			raise NativeToolCacheError("source-staging-unavailable") from error


def _copy_candidate(source_root: Path, destination_root: Path) -> None:
	try:
		resolved_source = source_root.resolve(strict=True)
		if not resolved_source.is_dir() or _is_link(source_root):
			raise NativeToolCacheError("unsafe-source-path")
		if _directory_identity(destination_root) is None:
			raise NativeToolCacheError("source-staging-unavailable")
		_copy_directory_contents(resolved_source, destination_root)
		os.utime(
			destination_root,
			ns=(_SOURCE_DIRECTORY_MTIME_NS, _SOURCE_DIRECTORY_MTIME_NS),
		)
	except NativeToolCacheError:
		raise
	except (OSError, RuntimeError, ValueError) as error:
		raise NativeToolCacheError("source-staging-unavailable") from error


def _source_owner_marker_is_valid(marker: Path) -> bool:
	if _is_link(marker) or not marker.is_dir():
		return False
	try:
		return next(marker.iterdir(), None) is None
	except OSError:
		return False
