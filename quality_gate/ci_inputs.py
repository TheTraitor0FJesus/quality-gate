"""Permit behavioral reuse only for closed, file-independent Python inputs."""

from __future__ import annotations

import ast
import builtins
import subprocess
from pathlib import Path, PurePosixPath

from .contracts import Manifest, ValidationError
from .operation_support import run_probe
from .python_scope import resolve_scope

_CONFIG = {
	"conftest.py",
	"pytest.ini",
	".pytest.ini",
	"pytest.toml",
	".pytest.toml",
	"pyproject.toml",
	"tox.ini",
	"setup.cfg",
}
_UNSAFE_NAMES = (
	set(vars(builtins)) - {"bool", "int", "str", "float", "bytes", "tuple", "list", "dict", "set"}
) | {"pytest_plugins"}
_MAX_MODULES = 64
_MAX_SOURCE = 256 * 1024


def _closed(source: bytes) -> bool:
	# Arbitrary imports, fixture hooks and dynamic calls can consume non-Python files.
	tree = ast.parse(source)
	functions = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
	for node in ast.walk(tree):
		if isinstance(node, ast.Name) and (node.id in _UNSAFE_NAMES or node.id.startswith("__")):
			return False
		if isinstance(
			node, (ast.Import, ast.ImportFrom, ast.ClassDef, ast.Attribute, ast.AsyncFunctionDef)
		):
			return False
		if isinstance(node, ast.FunctionDef) and (
			node.decorator_list or node.name.startswith("pytest_")
		):
			return False
		if isinstance(node, ast.Call) and (
			not isinstance(node.func, ast.Name) or node.func.id not in functions
		):
			return False
	return True


def independent_tests(root: Path, sha: str, manifest: Manifest) -> bool:
	"""Fail back to fresh execution rather than infer independence from file extensions."""
	try:
		listing = run_probe(["git", "ls-tree", "-rz", "--name-only", sha], cwd=root, timeout=10)
		if listing.returncode:
			return False
		paths = [PurePosixPath(p) for p in listing.stdout.decode().split("\0") if p]
		scope = resolve_scope(manifest, (p.as_posix() for p in paths))
		if scope.issues or any(not scope.targets(i) for i in range(len(manifest.python))):
			return False
		if not any(c.tests_applicable for c in manifest.python):
			return True
		if any(p.name in _CONFIG or p.suffix in {".pyc", ".so", ".pyd"} for p in paths):
			return False
		sources = [p for p in paths if p.suffix == ".py"]
		if len(sources) > _MAX_MODULES:
			return False
		for source in sources:
			blob = run_probe(["git", "show", f"{sha}:{source}"], cwd=root, timeout=5)
			if blob.returncode or len(blob.stdout) > _MAX_SOURCE or not _closed(blob.stdout):
				return False
		return True
	except (
		OSError,
		ValueError,
		ValidationError,
		SyntaxError,
		RecursionError,
		subprocess.TimeoutExpired,
	):
		return False
