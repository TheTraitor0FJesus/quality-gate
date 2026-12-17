"""Identify the Python inputs of a complete Git candidate before provisioning."""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from ..core.contracts import Manifest
from .operation_support import run_probe

_DOC = re.compile(r"(?:README|CHANGELOG|CONTRIBUTING|docs/[a-zA-Z0-9_-]+)\.md")
_WEB = frozenset({".js", ".css", ".jsx", ".ts", ".tsx"})


@dataclass(frozen=True)
class Inputs:
	candidate: str
	python: str


def _ordinary(path: str, manifest: Manifest) -> bool:
	file = PurePosixPath(path)
	for component in manifest.python:
		roots = (
			component.path,
			*component.source_roots,
			*component.stub_roots,
			*component.test_paths,
			*component.dependency_inputs,
			*component.analysis_paths,
		)
		if any(file.is_relative_to(root) for root in roots):
			return False
	if any(
		part in {"fixture", "fixtures", "test", "tests", "product", "assets", "data", "config"}
		for part in re.split(r"[/._-]", path.casefold())
	):
		return False
	for item in manifest.web:
		if file.is_relative_to(item.root):
			relative = file.relative_to(item.root)
			return (
				file.suffix in _WEB
				and not item.exclude
				and any(
					(PurePosixPath("/") / relative).match("/" + pattern)
					for pattern in (*item.javascript, *item.css)
				)
			)
	return bool(_DOC.fullmatch(path))


def candidate_inputs(
	root: Path, manifest: Manifest, *, index: Path | None = None, commit: str | None = None
) -> Inputs | None:
	"""Keep both name and mode even for ordinary docs: only content edits are eligible."""
	if (index is None) == (commit is None):
		raise ValueError("select one captured index or commit")
	try:
		command = (
			["git", "ls-tree", "-rz", str(commit)]
			if commit is not None
			else ["git", "ls-files", "--stage", "-z"]
		)
		result = run_probe(
			command,
			cwd=root,
			environment={**os.environ, "GIT_INDEX_FILE": str(index)} if index else None,
			timeout=30,
		)
		if result.returncode or not result.stdout.endswith(b"\0"):
			return None
		all_files = hashlib.sha256()
		python = hashlib.sha256()
		for record in result.stdout[:-1].split(b"\0"):
			metadata, raw = record.split(b"\t", 1)
			mode, second, third = metadata.split()
			if mode not in {b"100644", b"100755"}:
				return None
			if (index and third != b"0") or (commit and second != b"blob"):
				return None
			blob = second if index else third
			header = mode + b" " + raw + b"\0"
			all_files.update(header + blob + b"\0")
			python.update(header)
			if mode != b"100644" or not _ordinary(raw.decode(), manifest):
				python.update(blob)
			python.update(b"\0")
		return Inputs(all_files.hexdigest(), python.hexdigest())
	except (OSError, ValueError, subprocess.TimeoutExpired):
		return None
