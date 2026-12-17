"""Permit behavioral reuse only for closed, file-independent Python inputs."""

from __future__ import annotations

import ast
import builtins
import hashlib
import json
import subprocess
import tomllib
from pathlib import Path, PurePosixPath

from ..core.contracts import Manifest, ValidationError
from ..core.python_scope import resolve_scope
from ..process.operation_support import run_probe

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


def _closed(source: bytes, *, exact: bool) -> bool:
	# Arbitrary imports, fixture hooks and dynamic calls can consume non-Python files.
	tree = ast.parse(source)
	functions = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
	for node in ast.walk(tree):
		if exact and isinstance(node, ast.ImportFrom) and node.level == 0 and node.module == "math":
			if any(item.name.startswith("_") or item.name == "*" for item in node.names):
				return False
			functions.update(item.asname or item.name for item in node.names)
			continue
		if isinstance(node, ast.Name) and (node.id in _UNSAFE_NAMES or node.id.startswith("__")):
			return False
		if isinstance(
			node,
			(
				ast.Import,
				ast.ImportFrom,
				ast.ClassDef,
				ast.Attribute,
				ast.AsyncFunctionDef,
				ast.Set,
				ast.SetComp,
			),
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


def _independent_file(root: Path, sha: str, path: PurePosixPath, *, exact: bool) -> bool:
	if path.name in _CONFIG and not (exact and path.name == "pyproject.toml"):
		return False
	if path.suffix != ".py" and path.name != "pyproject.toml":
		return path.suffix not in {".pyc", ".so", ".pyd"}
	blob = run_probe(["git", "show", f"{sha}:{path}"], cwd=root, timeout=5)
	if blob.returncode or len(blob.stdout) > _MAX_SOURCE:
		return False
	if path.name == "pyproject.toml":
		return "pytest" not in tomllib.loads(blob.stdout.decode()).get("tool", {})
	return _closed(blob.stdout, exact=exact)


def compatible_scope(
	root: Path, sha: str, manifest: Manifest, *, exact: bool = False, targets_only: bool = False
) -> bool:
	"""Fail back to fresh execution rather than infer independence from file extensions."""
	try:
		listing = run_probe(["git", "ls-tree", "-rz", "--name-only", sha], cwd=root, timeout=10)
		if listing.returncode:
			return False
		paths = [PurePosixPath(p) for p in listing.stdout.decode().split("\0") if p]
		scope = resolve_scope(manifest, (p.as_posix() for p in paths))
		if scope.issues or any(not scope.targets(i) for i in range(len(manifest.python))):
			return False
		if targets_only or not any(c.tests_applicable for c in manifest.python):
			return True
		if not exact and sum(p.suffix == ".py" for p in paths) > _MAX_MODULES:
			return False
		return all(_independent_file(root, sha, path, exact=exact) for path in paths)
	except (
		OSError,
		ValueError,
		TypeError,
		ValidationError,
		SyntaxError,
		RecursionError,
		subprocess.TimeoutExpired,
	):
		return False


def markdown_only(root: Path, base: str, sha: str) -> bool:
	try:
		return _regular_markdown_diff(root, base, sha)
	except (OSError, ValueError, subprocess.TimeoutExpired):
		return False


def _regular_markdown_diff(root: Path, base: str, sha: str) -> bool:
	"""No rename inference: each removed and added path must qualify on its own."""
	result = run_probe(
		["git", "diff-tree", "-r", "--raw", "--no-renames", "-z", base, sha, "--"],
		cwd=root,
		timeout=15,
	)
	fields = result.stdout.split(b"\0")
	if result.returncode or not result.stdout or fields.pop() or len(fields) % 2:
		return False
	for metadata, path in zip(fields[::2], fields[1::2], strict=True):
		old, new, _, _, change = metadata.removeprefix(b":").split()
		if not path.endswith(b".md") or change not in {b"M", b"A", b"D"}:
			return False
		if not {old, new} <= {b"100644", b"100755", b"000000"}:
			return False
	return True


def installed_key(root: Path, interpreter: str, group: str) -> str:
	"""Hash the actual installed import trees, not checkout-specific venv records."""
	from ..environments.distribution import DistributionError
	from ..environments.launcher import prepare
	from ..environments.runtime import RuntimeUnavailable

	try:
		prepared = prepare(root)
		digest = hashlib.sha256(interpreter.encode())
		digest.update(json.dumps(prepared.release_manifest.as_dict(), sort_keys=True).encode())
		seen: dict[Path, bytes] = {}
		for runtime in prepared.runtimes:
			if not runtime.current or not runtime.python or not runtime.contents:
				return ""
			if runtime.path not in seen:
				seen[runtime.path] = _packages(runtime.path, runtime.python, group)
			digest.update(seen[runtime.path])
		return digest.hexdigest() if prepared.runtimes else ""
	except (OSError, ValueError, DistributionError, RuntimeUnavailable):
		return ""


def _tool_digest(tool: Path) -> bytes:
	with tool.open("rb") as stream:
		# Installed console scripts embed the runner-specific venv in the shebang.
		if not stream.readline(512).startswith(b"#!"):
			stream.seek(0)
		return hashlib.file_digest(stream, "sha256").digest()


def _packages(path: Path, python: Path, group: str) -> bytes:
	digest = hashlib.sha256(python.read_bytes())
	for name in ("ruff", "deptry", "mypy"):
		tool = python.parent / name
		if tool.is_file():
			digest.update(name.encode() + _tool_digest(tool))
	site = path / "lib/python3.12/site-packages"
	if not site.is_dir():
		raise ValueError("unavailable installation")
	for file in sorted(site.rglob("*")):
		if file.is_symlink():
			raise ValueError("external dependency input")
		if not file.is_file():
			continue
		if (
			file.name == "entry_points.txt"
			and group != "static"
			and "[pytest11]" in file.read_text(encoding="utf-8")
		):
			raise ValueError("unverified pytest plugin inputs")
		if file.parent.name == "__pycache__" and file.suffix == ".pyc":
			continue
		if file.parent.name.endswith(".dist-info") and file.name in {"RECORD", "direct_url.json"}:
			continue
		digest.update(file.relative_to(site).as_posix().encode() + b"\0")
		with file.open("rb") as stream:
			digest.update(hashlib.file_digest(stream, "sha256").digest())
	return digest.digest()
