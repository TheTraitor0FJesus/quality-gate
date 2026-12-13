"""Resolve declared and indirect dependency installation inputs."""

from __future__ import annotations

import hashlib
import os
import re
import tomllib
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname

from .contracts import PythonComponent
from .path_safety import is_link_or_reparse


def _raise_walk_error(error: OSError) -> None:
	raise error


def _file_identity(root: Path, relative: str) -> dict[str, object]:
	path = (root / relative).resolve()
	if root.resolve() not in path.parents and path != root.resolve():
		raise ValueError(f"dependency input escapes the repository: {relative}")
	try:
		# Git index snapshots use LF when a Windows checkout materializes CRLF.
		content = path.read_bytes().replace(b"\r\n", b"\n")
	except (OSError, UnicodeError) as error:
		raise ValueError(f"dependency input is unavailable: {relative}") from error
	return {"path": relative.replace("\\", "/"), "sha256": hashlib.sha256(content).hexdigest()}


def _uses_setuptools(project: Path) -> bool:
	config = project / "pyproject.toml"
	if not config.is_file():
		return (project / "setup.py").is_file()
	with config.open("rb") as stream:
		build = tomllib.load(stream).get("build-system", {})
	return (
		isinstance(build, dict)
		and "backend-path" not in build
		and build.get("build-backend", "setuptools.build_meta")
		in ("setuptools.build_meta", "setuptools.build_meta:__legacy__")
	)


def _build_is_source(project: Path, folder: Path) -> bool:
	# Don't execute setup.py. A package_dir may assemble the path from components.
	path = folder.relative_to(project).as_posix().encode()
	for name in ("setup.py", "setup.cfg", "pyproject.toml"):
		config = project / name
		if not config.is_file():
			continue
		data = config.read_bytes()
		if path in data or (name == "setup.py" and b"package_dir" in data and b"build" in data):
			return True
	return any(folder.glob("*.egg-info/PKG-INFO"))


def _source_directory(project: Path, folder: Path, repository: Path, setuptools: bool) -> bool:
	if folder.name in {".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}:
		return False
	if folder.parent == repository and folder.name in {"temp", ".venv", ".quality-gate-ci"}:
		return False
	if not setuptools:
		return True
	# Setuptools writes these outputs beside the sources during a local pip install.
	if folder.name.endswith(".egg-info") and (folder / "PKG-INFO").is_file():
		return False
	return not (
		folder.parent == project / "build"
		and (folder.name == "lib" or folder.name.startswith(("bdist.", "lib.")))
		and not _build_is_source(project, folder)
	)


def _source_digest(path: Path, repository: Path) -> str:
	if path.is_file():
		return hashlib.sha256(path.read_bytes()).hexdigest()
	if not path.is_dir():
		raise ValueError("local dependency input is unavailable")
	setuptools = _uses_setuptools(path)
	digest = hashlib.sha256()
	for directory, folders, names in os.walk(path, onerror=_raise_walk_error):
		folders[:] = sorted(
			name
			for name in folders
			if _source_directory(path, Path(directory) / name, repository, setuptools)
		)
		for name in (*folders, *sorted(names)):
			entry = Path(directory) / name
			if is_link_or_reparse(entry.lstat()):
				raise ValueError("unsafe local dependency input")
			if name in folders or name.endswith(".pyc") or name == ".git":
				continue
			digest.update(entry.relative_to(path).as_posix().encode() + b"\0")
			data = entry.read_bytes()
			if b"\0" not in data:
				data = data.replace(b"\r\n", b"\n")
			digest.update(hashlib.sha256(data).digest())
	return digest.hexdigest()


def parallel_extra() -> bool:
	"""Select the provider test extra at installation, never after publication."""
	return os.environ.get("QUALITY_GATE_TEST_PARALLEL") == "1"


def dependencies(root: Path, component: PythonComponent) -> tuple[dict[str, object], ...]:
	"""Resolve installation files from the exact candidate, not its working checkout."""
	result = [_file_identity(root, name) for name in component.dependency_inputs]
	pending = [
		root / name
		for name in component.dependency_inputs
		if Path(name).name.startswith("requirements")
	]
	private = False
	try:
		if any(Path(name).name == "pyproject.toml" for name in component.dependency_inputs):
			private = True
			result.append({"project": _source_digest(root, root), "parallel": parallel_extra()})
		private |= _requirements(root, pending, result)
	except OSError as error:
		raise ValueError("dependency inputs are unavailable") from error
	if private:
		result.append({"isolated": component.name})
	return tuple(result)


def _requirements(root: Path, pending: list[Path], result: list[dict[str, object]]) -> bool:
	seen: set[Path] = set()
	private = False
	while pending:
		path = pending.pop()
		if path in seen:
			continue
		seen.add(path)
		for raw in path.read_text(encoding="utf-8-sig").splitlines():
			line = raw.partition("#")[0].strip()
			if not line or re.fullmatch(r"[\w.-]+==[\w.+-]+", line):
				continue
			include = re.fullmatch(r"(?:-[rc]|--requirement|--constraint)[ =]*(.+)", line)
			if include:
				nested = (path.parent / include[1].strip("'\"")).resolve()
				relative = nested.relative_to(root.resolve()).as_posix()
				result.append(_file_identity(root, relative))
				pending.append(nested)
				continue
			private = True
			local = _local_input(root, line)
			if local is not None:
				result.append({"local": local})
	return private


def _local_input(root: Path, line: str) -> str | None:
	value = re.sub(r"^(?:-e|--editable|-f|--find-links)[ =]*", "", line)
	value = value.split(" @ ")[-1].strip("'\"")
	if value.startswith("file:"):
		local = Path(url2pathname(urlsplit(value).path))
	elif "://" not in value and (
		value.startswith(".") or "/" in value or "\\" in value or (root / value).exists()
	):
		local = root / value
	else:
		return None
	if not local.resolve().is_relative_to(root.resolve()) and not value.startswith("file:"):
		raise ValueError("local dependency escapes the repository")
	return _source_digest(local, root)
