"""Real pinned analyzers account for external files through the native staged seam."""

from __future__ import annotations

import subprocess
import sys
import sysconfig
from pathlib import Path

import pytest

# Importing this function registers the fixture for tests in this module.
from test_native_gate_pytest import native_hook_root as native_hook_root
from test_native_gate_queue import (
	_GATE_TIMEOUT_SECONDS,
	_load_native_bridge,
	_prepare_native_fixture,
)

from quality_gate.contracts import load_manifest
from quality_gate.hooks import commit_gate_timeout_seconds
from quality_gate.runtime import RuntimeManager

_LONG_ARGUMENT_SCOPE_FILES = 700
_EXIT_UNCHECKED = 2
_STUB_EXCLUSION = (
	'\n[[python_scope_exclusions]]\nname = "stub"\npaths = ["app/api.pyi"]\n'
	'reason = "Intentional stub exclusion fixture."\n'
)


@pytest.mark.parametrize(
	"target",
	[
		"tests/test_external.py",
		"tools/helper.py",
		"tests/conftest.py",
		"tools/api.pyi",
		"build/helper.py",
		"app/stubs/api.pyi",
	],
)
@pytest.mark.parametrize("kind", ["ruff", "format", "mypy"])
def test_native_staged_external_violation_and_repair(
	native_hook_root: Path, monkeypatch: pytest.MonkeyPatch, target: str, kind: str
) -> None:
	bridge, _ = _load_native_bridge()
	repository, staged_path, cache, _ = _prepare_native_fixture(
		native_hook_root, Path(__file__).resolve().parents[1], bridge, monkeypatch
	)
	version = f"{sys.version_info.major}.{sys.version_info.minor}"
	manifest_path = repository / "quality-gate.toml"
	manifest_path.write_text(
		staged_path.read_text(encoding="utf-8")
		.replace('domains = ["repository"]', 'domains = ["repository", "python"]')
		.replace(f"gate_timeout_seconds = {_GATE_TIMEOUT_SECONDS}", "gate_timeout_seconds = 120")
		+ f'''\n[[python]]
name = "app"
path = "app"
python_version = "{version}"
dependency_inputs = []
test_paths = ["tests"]
tests_applicable = true
source_roots = ["tools", "build"]
stub_roots = ["stubs"]
''',
		encoding="utf-8",
	)
	for directory in ("app", "tests", "tools", "build", "app/stubs"):
		(repository / directory).mkdir(parents=True, exist_ok=True)
	(repository / "build/support.py").write_text("VALUE = 1\n", encoding="utf-8")
	(repository / "app/stubs/support.pyi").write_text("VALUE: int\n", encoding="utf-8")
	(repository / "tools/support.py").write_text("VALUE = 1\n", encoding="utf-8")
	(repository / "app/main.py").write_text("VALUE = 1\n", encoding="utf-8")
	(repository / "tests/test_static.py").write_text(
		"def test_static() -> None:\n\traise AssertionError\n", encoding="utf-8"
	)
	bad = {
		"ruff": "import os\n",
		"format": "VALUE=1\n",
		"mypy": "def result() -> tuple[int, str]:\n\treturn (1, 2)\n",
	}[kind]
	good = (
		"VALUE = 1\n"
		if kind != "mypy"
		else 'def result() -> tuple[int, str]:\n\treturn (1, "ok")\n'
	)
	file = repository / target
	file.write_text(bad, encoding="utf-8")
	subprocess.run(["git", "add", "--", "."], cwd=repository, check=True, capture_output=True)
	manifest = load_manifest(repository)

	def reuse_tools(python: Path, _root: Path, _inputs: tuple[str, ...]) -> None:
		runtime = python.parent.parent
		site = runtime / (
			"Lib/site-packages" if sys.platform == "win32" else f"lib/python{version}/site-packages"
		)
		(site / "test-tools.pth").write_text(sysconfig.get_path("purelib") + "\n", encoding="utf-8")

	prepared = RuntimeManager(cache).ensure(
		repository,
		manifest,
		manifest.python[0],
		python_executable=Path(sys.executable),
		install=reuse_tools,
	)
	assert prepared.current, prepared.reason
	staged = bridge._staged_manifest(repository)
	bridge.__dict__["COMMIT_GATE_TIMEOUT_SECONDS"] = commit_gate_timeout_seconds(staged)
	file.write_text(good, encoding="utf-8")
	index_before = subprocess.run(
		["git", "write-tree"], cwd=repository, check=True, capture_output=True
	).stdout

	def check() -> subprocess.CompletedProcess[str]:
		result: subprocess.CompletedProcess[str] = bridge.run_released_command(
			repository,
			["--root", str(repository), "check", "--verbose"],
			manifest=staged,
			capture_output=True,
		)
		return result

	negative = check()
	assert negative.returncode == 1, negative.stdout + negative.stderr
	assert "repository.python_analysis_scope: passed" in negative.stdout
	assert f"python.component_1.{kind}: failed" in negative.stdout
	assert file.read_text(encoding="utf-8") == good
	assert (
		subprocess.run(
			["git", "write-tree"], cwd=repository, check=True, capture_output=True
		).stdout
		== index_before
	)
	subprocess.run(["git", "add", "--", target], cwd=repository, check=True, capture_output=True)
	repaired = check()
	assert repaired.returncode == 0, repaired.stdout + repaired.stderr
	assert f"python.component_1.{kind}: passed" in repaired.stdout


@pytest.mark.parametrize("sibling_stub", [False, True, "excluded"])
def test_native_staged_large_owned_scope_fits_windows_process_arguments(
	native_hook_root: Path, monkeypatch: pytest.MonkeyPatch, sibling_stub: bool | str
) -> None:
	"""A supported large Python scope must reach both analyzers on Windows."""
	bridge, _ = _load_native_bridge()
	repository, staged_path, cache, _ = _prepare_native_fixture(
		native_hook_root, Path(__file__).resolve().parents[1], bridge, monkeypatch
	)
	version = f"{sys.version_info.major}.{sys.version_info.minor}"
	manifest_path = repository / "quality-gate.toml"
	manifest_path.write_text(
		staged_path.read_text(encoding="utf-8")
		.replace('domains = ["repository"]', 'domains = ["repository", "python"]')
		.replace(f"gate_timeout_seconds = {_GATE_TIMEOUT_SECONDS}", "gate_timeout_seconds = 300")
		+ f'''\n[[python]]
name = "app"
path = "app"
python_version = "{version}"
dependency_inputs = []
test_paths = []
tests_applicable = false
tests_reason = "Fixture checks large static-analysis targets."
source_roots = ["tools"]
''',
		encoding="utf-8",
	)
	if sibling_stub == "excluded":
		manifest_path.write_text(
			manifest_path.read_text(encoding="utf-8") + _STUB_EXCLUSION,
			encoding="utf-8",
		)
	(repository / "app").mkdir()
	(repository / "tools").mkdir()
	# Unique, long paths exceed CreateProcess's direct command-line bound.
	for index in range(1 if sibling_stub else _LONG_ARGUMENT_SCOPE_FILES):
		module = f"module_{index:04d}_with_a_stable_long_name_for_argv_coverage.py"
		(repository / "tools" / module).write_text("VALUE: int = 1\n", encoding="utf-8")
	(repository / "app/main.py").write_text("VALUE: int = 1\n", encoding="utf-8")
	if sibling_stub:
		(repository / "app/api.py").write_text(
			'def value() -> int:\n\treturn "bad"\n', encoding="utf-8"
		)
		(repository / "app/api.pyi").write_text("def value() -> int: ...\n", encoding="utf-8")
	subprocess.run(["git", "add", "--", "."], cwd=repository, check=True, capture_output=True)
	manifest = load_manifest(repository)

	def reuse_tools(python: Path, _root: Path, _inputs: tuple[str, ...]) -> None:
		runtime = python.parent.parent
		site = runtime / (
			"Lib/site-packages" if sys.platform == "win32" else f"lib/python{version}/site-packages"
		)
		(site / "test-tools.pth").write_text(sysconfig.get_path("purelib") + "\n", encoding="utf-8")

	prepared = RuntimeManager(cache).ensure(
		repository,
		manifest,
		manifest.python[0],
		python_executable=Path(sys.executable),
		install=reuse_tools,
	)
	assert prepared.current, prepared.reason
	staged = bridge._staged_manifest(repository)
	bridge.__dict__["COMMIT_GATE_TIMEOUT_SECONDS"] = commit_gate_timeout_seconds(staged)
	result = bridge.run_released_command(
		repository,
		["--root", str(repository), "check", "--verbose"],
		manifest=staged,
		capture_output=True,
	)
	if sibling_stub:
		assert result.returncode == _EXIT_UNCHECKED, result.stdout + result.stderr
		assert "python.component_1.mypy: unchecked" in result.stdout
		if sibling_stub == "excluded":
			manifest_path.write_text(
				manifest_path.read_text(encoding="utf-8").replace(_STUB_EXCLUSION, ""),
				encoding="utf-8",
			)
		(repository / "app/api.pyi").unlink()
		if sibling_stub == "excluded":
			repaired_manifest = load_manifest(repository)
			assert (
				RuntimeManager(cache)
				.ensure(
					repository,
					repaired_manifest,
					repaired_manifest.python[0],
					python_executable=Path(sys.executable),
					install=reuse_tools,
				)
				.current
			)
		subprocess.run(["git", "add", "--all"], cwd=repository, check=True, capture_output=True)
		negative = bridge.run_released_command(
			repository,
			["--root", str(repository), "check", "--verbose"],
			manifest=staged,
			capture_output=True,
		)
		assert negative.returncode == 1, negative.stdout + negative.stderr
		assert "python.component_1.mypy: failed" in negative.stdout
		(repository / "app/api.py").write_text(
			"def value() -> int:\n\treturn 1\n", encoding="utf-8"
		)
		subprocess.run(["git", "add", "--all"], cwd=repository, check=True, capture_output=True)
		result = bridge.run_released_command(
			repository,
			["--root", str(repository), "check", "--verbose"],
			manifest=staged,
			capture_output=True,
		)
	assert result.returncode == 0, result.stdout + result.stderr
	assert "repository.python_analysis_scope: passed" in result.stdout
	assert "python.component_1.ruff: passed" in result.stdout
	assert "python.component_1.mypy: passed" in result.stdout
