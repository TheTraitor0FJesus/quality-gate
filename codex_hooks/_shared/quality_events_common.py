"""quality events shared definitions.

Bounded, content-addressed attribution of completed Codex mutations.

This module identifies content only. Mechanism code owns checking and writing it.
The executable boundary accepts one Codex event and emits the version 1 handoff.
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import Any

from _shared.quality_diagnostics import DiagnosticError

SCHEMA = 1


PROJECT_MARKERS = ("quality-gate.toml", ".git")


MAX_EVENT_BYTES = 2 * 1024 * 1024


MAX_EVENT_ID_CHARS = 256


MAX_FILES = 10


MAX_FILE_BYTES = 128 * 1024


MAX_BATCH_BYTES = 1024 * 1024


MAX_PATH_CHARS = 4096


MAX_SNAPSHOT_ENTRIES = 4096


MAX_SNAPSHOT_BYTES = 32 * 1024 * 1024


SNAPSHOT_DEADLINE_SECONDS = 10.0


STALE_INCOMPLETE_SNAPSHOT_SECONDS = 30.0


SNAPSHOT_EXCLUDED_DIRS = {
	"__pycache__",
	".mypy_cache",
	".pytest_cache",
	".ruff_cache",
	".venv",
	".quality-gate-tmp",
}


EXECUTION_ENVELOPE = re.compile(
	r"\AExit code: (-?[0-9]{1,10})\r?\n"
	r"Wall time: [0-9]+(?:\.[0-9]+)? seconds\r?\nOutput:\r?\n"
)


class AttributionError(DiagnosticError):
	"""An event cannot establish complete, safe touched-content coverage."""


def project_root(directory: Path) -> Path:
	"""Use the nearest project marker, including a Git worktree's .git file."""
	directory = directory.resolve()
	for candidate in (directory, *directory.parents):
		if any((candidate / marker).exists() for marker in PROJECT_MARKERS):
			return candidate
	return directory


def is_junction(path: Path) -> bool:
	"""Check junctions when running on Python versions that expose the API."""
	check_junction = getattr(path, "is_junction", None)
	return bool(check_junction()) if callable(check_junction) else False


def safe_path(raw: str, cwd: Path) -> tuple[Path, Path]:
	"""Resolve explicit absolute paths while rejecting link traversal and escapes."""
	if not raw or "\x00" in raw or len(raw) > MAX_PATH_CHARS:
		raise AttributionError("unsafe_path")
	path = Path(raw)
	absolute = Path(os.path.abspath(path if path.is_absolute() else cwd / path))
	for parent in (absolute, *absolute.parents):
		if parent.is_symlink() or is_junction(parent):
			raise AttributionError("unsafe_path")
	absolute = absolute.resolve()
	root = project_root(cwd)
	if not absolute.is_relative_to(root):
		if not path.is_absolute():
			raise AttributionError("unsafe_path")
		root = project_root(absolute.parent)
	return absolute, root


def content_record(path: Path, root: Path, operation: str) -> dict[str, Any]:
	"""Hash a complete regular file, or record a confirmed deletion without reading."""
	identity: dict[str, Any] = {
		"root": str(root),
		"path": path.relative_to(root).as_posix(),
		"operation": operation,
		"sha256": None,
		"size": 0,
	}
	if operation == "deleted":
		if path.exists():
			raise AttributionError("mutation_not_confirmed")
		return identity
	if not path.is_file():
		raise AttributionError("unreadable_file")
	with path.open("rb") as source:
		content = source.read(MAX_FILE_BYTES + 1)
	if len(content) > MAX_FILE_BYTES:
		raise AttributionError(
			"file_size_limit",
			limit_dimension="file_bytes",
			observed=len(content),
			allowed=MAX_FILE_BYTES,
			root=str(root),
			input_paths=[path.relative_to(root).as_posix()],
		)
	identity.update(sha256=hashlib.sha256(content).hexdigest(), size=len(content))
	return identity
