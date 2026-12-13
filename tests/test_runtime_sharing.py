import hashlib
import subprocess
import sys
import sysconfig
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest
from test_pytest_ci import _candidate
from test_runtime_cli import short_runtime_cache as short_runtime_cache
from test_runtime_coverage import _coverage_wheel

from quality_gate.contracts import load_manifest
from quality_gate.distribution import DistributionError, ExternalTool, ReleaseManifest
from quality_gate.runtime import (
	RuntimeManager,
	RuntimeUnavailable,
	runtime_fingerprint,
	runtime_identity,
)


def test_concurrent_components_share_only_preparation(
	tmp_path: Path,
	short_runtime_cache: Path,
	record_testsuite_property: Callable[[str, object], None],
) -> None:
	manifest = load_manifest(Path(__file__).parent / "fixtures" / "valid")
	components = tuple(
		replace(
			manifest.python[0],
			name=f"app{i}",
			path=f"src{i}",
			test_paths=(f"tests{i}",),
			timeout_seconds=60 + i,
			python_version=f"{sys.version_info.major}.{sys.version_info.minor}",
			dependency_inputs=(),
		)
		for i in range(9)
	)
	manifest = replace(manifest, python=components)
	manager = RuntimeManager(short_runtime_cache)
	installs: list[Path] = []

	def install(python: Path, root: Path, inputs: tuple[str, ...]) -> None:
		assert root == tmp_path and not inputs
		installs.append(python)
		(python.parent / "tool").write_bytes(b"installed")

	def setup(index: int) -> Path:
		result = manager.ensure(
			tmp_path,
			manifest,
			components[index],
			python_executable=Path(sys.executable),
			install=install,
		)
		assert result.current and result.python
		return result.python

	start = time.monotonic()
	with ThreadPoolExecutor(max_workers=2) as pool:
		paths = list(pool.map(setup, range(len(components))))
	cold = time.monotonic() - start
	assert len(installs) == len(set(paths)) == 1
	start = time.monotonic()
	assert [setup(i) for i in range(len(components))] == paths
	warm = time.monotonic() - start
	assert len(installs) == 1
	assert len(
		{runtime_fingerprint(runtime_identity(tmp_path, manifest, c)) for c in components}
	) == len(components)
	record_testsuite_property("cold_seconds", cold)
	record_testsuite_property("warm_seconds", warm)
	(paths[0].parent / "tool").unlink()
	for component in components:
		assert not manager.inspect(
			tmp_path, runtime_identity(tmp_path, manifest, component)
		).current


@pytest.mark.parametrize(
	"module",
	[
		"src/acme/build/__init__.py",
		"build/backend.py",
		"build/lib/module.py",
		"temp/tool.py",
		"dist/plugin.py",
	],
)
def test_nested_constraints_and_local_sources_bind_preparation(tmp_path: Path, module: str) -> None:
	manifest = load_manifest(Path(__file__).parent / "fixtures" / "valid")
	component = replace(manifest.python[0], dependency_inputs=("requirements.txt",))
	(tmp_path / "requirements.txt").write_text("-r deps/base.txt\n", encoding="utf-8")
	(tmp_path / "deps").mkdir()
	(tmp_path / "deps/base.txt").write_text("-c pins.txt\n-e ./pkg\n", encoding="utf-8")
	pins = tmp_path / "deps/pins.txt"
	pins.write_text("test==1\n", encoding="utf-8")
	(tmp_path / "pkg").mkdir()
	(tmp_path / "pkg/pyproject.toml").write_text(
		'[build-system]\nrequires = []\nbackend-path = ["build"]\nbuild-backend = "backend"\n',
		encoding="utf-8",
	)
	source = tmp_path / "pkg" / module
	source.parent.mkdir(parents=True)
	source.write_bytes(b"first")
	manager = RuntimeManager(tmp_path / "c")

	def path() -> Path:
		return manager.path_for(tmp_path, runtime_identity(tmp_path, manifest, component))

	before = path()
	pins.write_text("test==2\n", encoding="utf-8")
	changed = path()
	assert changed != before
	source.write_bytes(b"second")
	assert path() != changed


@pytest.mark.parametrize("mutate", [None, "unexpected", "runtime.json"])
def test_shared_runtime_runs_each_selection_unless_modified(
	tmp_path: Path, mutate: str | None, short_runtime_cache: Path
) -> None:
	from quality_gate.pytest_ci import run_tests

	source = "import sys\nfrom pathlib import Path\ndef test_probe():\n    assert True\n"
	if mutate:
		source += f"    (Path(sys.prefix) / {mutate!r}).write_bytes(b'{{}}')\n"
	prepared, sha = _candidate(tmp_path, source)
	version = f"{sys.version_info.major}.{sys.version_info.minor}"
	first = replace(prepared.manifest.python[0], dependency_inputs=(), python_version=version)
	second = replace(first, name="second", test_paths=("tests/test_probe.py",))
	manifest = replace(prepared.manifest, python=(first, second))

	def install(python: Path, _root: Path, _inputs: tuple[str, ...]) -> None:
		site = f"lib/python{version}/site-packages"
		(python.parent.parent / site / "tools.pth").write_text(
			sysconfig.get_path("purelib") + "\n", encoding="utf-8"
		)

	prepared = replace(prepared, cache_root=short_runtime_cache)
	manager = RuntimeManager(prepared.cache_root)
	runtime = manager.ensure(prepared.root, manifest, first, install=install)
	prepared = replace(
		prepared,
		manifest=manifest,
		runtimes=(runtime, runtime),
		runtime_identities=tuple(
			runtime_identity(prepared.root, manifest, c) for c in manifest.python
		),
	)
	result = run_tests(prepared, tmp_path / "evidence", source_sha=sha)
	one, two = result["components"]
	assert one["status"] == "passed", result
	if mutate:
		assert two.get("reason") == "runtime_unavailable", result
	else:
		assert result["status"] == "passed", result
		assert one["arguments"][-1] == "tests"
		assert two["arguments"][-1] == "tests/test_probe.py"
		assert one["junit"] != two["junit"]


@pytest.mark.parametrize("damage", ["metadata", "executable", "lock"])
def test_damaged_runtime_never_overwrites_other_entries(
	short_runtime_cache: Path, tmp_path: Path, damage: str
) -> None:
	manifest = load_manifest(Path(__file__).parent / "fixtures" / "valid")
	component = replace(manifest.python[0], dependency_inputs=())
	manager = RuntimeManager(short_runtime_cache)
	identity = runtime_identity(tmp_path, manifest, component)
	target = manager.path_for(tmp_path, identity)
	legacy = target.parent / runtime_fingerprint(identity)
	legacy.mkdir(parents=True)
	marker = legacy / "runtime.json"
	marker.write_bytes(b"legacy")
	assert not manager.inspect(tmp_path, identity).current
	if damage == "lock":
		lock = target.parent / f".{target.name}.lock"
		lock.touch()
		with pytest.raises(DistributionError, match="locked"):
			manager.ensure(tmp_path, manifest, component, lock_timeout_seconds=0)
		assert lock.exists()
	else:
		current = manager.ensure(tmp_path, manifest, component)
		assert current.current and current.python
		if damage == "metadata":
			(target / "runtime.json").write_bytes(b"{")
		else:
			current.python.unlink()
		with pytest.raises(RuntimeUnavailable, match="clean runtime"):
			manager.ensure(tmp_path, manifest, component)
	assert not manager.inspect(tmp_path, identity).current
	assert marker.read_bytes() == b"legacy"


def test_identical_direct_pins_share_but_install_options_are_private(tmp_path: Path) -> None:
	manifest = load_manifest(Path(__file__).parent / "fixtures" / "valid")
	first = replace(manifest.python[0], dependency_inputs=("requirements.txt",))
	second = replace(first, name="other")
	manager = RuntimeManager(tmp_path / "cache")
	requirements = tmp_path / "requirements.txt"
	requirements.write_bytes(b"fixture==1")
	identity = runtime_identity(tmp_path, manifest, first)
	path = manager.path_for(tmp_path, identity)
	assert path == manager.path_for(tmp_path, runtime_identity(tmp_path, manifest, second))
	assert path != manager.path_for(
		tmp_path, replace(identity, toolchain=(*identity.toolchain, "other"))
	)
	assert path != manager.path_for(tmp_path, replace(identity, policy_release="v99.0.0"))
	requirements.write_bytes(b"--no-index\nfixture==1")
	assert manager.path_for(
		tmp_path, runtime_identity(tmp_path, manifest, first)
	) != manager.path_for(tmp_path, runtime_identity(tmp_path, manifest, second))


def test_another_interpreter_prepares_an_independent_working_environment(
	tmp_path: Path, short_runtime_cache: Path
) -> None:
	manifest = load_manifest(Path(__file__).parent / "fixtures" / "valid")
	component = replace(manifest.python[0], dependency_inputs=())
	manager = RuntimeManager(short_runtime_cache)
	first = manager.ensure(tmp_path, manifest, component)
	assert first.current and first.python
	second = manager.ensure(tmp_path, manifest, component, python_executable=first.python)
	assert second.current and second.python and first.path != second.path
	for runtime in (first, second):
		assert runtime.python
		result = subprocess.run(
			[str(runtime.python), "-I", "-B", "-c", "import sys; print(sys.prefix)"],
			check=True,
			capture_output=True,
			text=True,
			timeout=30,
		)
		assert Path(result.stdout.strip()) == runtime.path


@pytest.mark.parametrize("kind", ["wheel", "native"])
def test_changed_policy_tool_blocks_publication(
	short_runtime_cache: Path, tmp_path: Path, kind: str
) -> None:
	manifest = load_manifest(Path(__file__).parent / "fixtures" / "valid")
	component = replace(manifest.python[0], dependency_inputs=())
	manager = RuntimeManager(short_runtime_cache)
	other = replace(manifest, policy_release="v2.0.0")
	ready = manager.ensure(tmp_path, other, component)
	wheels = short_runtime_cache / "tools"
	wheels.mkdir()
	if kind == "wheel":
		artifact = _coverage_wheel(wheels, "1.0")
	else:
		artifact = wheels / "fixture-tool"
		artifact.write_bytes(b"tool")
	tool = ExternalTool(
		"fixture", "1.0", artifact.name, hashlib.sha256(artifact.read_bytes()).hexdigest()
	)
	release = ReleaseManifest(manifest.policy_release, (), (tool,))

	def replace_tool(python: Path, _root: Path, _inputs: tuple[str, ...]) -> None:
		if kind == "wheel":
			(metadata,) = python.parent.parent.rglob("coverage-1.0.dist-info/METADATA")
			metadata.write_text("Name: coverage\nVersion: 2.0\n", encoding="utf-8")
		else:
			target = python.parent / artifact.name
			assert target.read_bytes() == b"tool"
			target.write_bytes(b"changed")

	with pytest.raises(RuntimeUnavailable, match=r"installed (packages|tool)"):
		manager.ensure(
			tmp_path,
			manifest,
			component,
			install=replace_tool,
			policy_root=wheels,
			release_manifest=release,
		)
	assert not manager.inspect(
		tmp_path, runtime_identity(tmp_path, manifest, component)
	).path.exists()
	assert manager.inspect(tmp_path, runtime_identity(tmp_path, other, component)) == ready


@pytest.mark.parametrize(
	("config", "declaration"),
	[
		("setup.py", "from setuptools import setup\nsetup(package_dir={'': 'build/lib'})\n"),
		(
			"setup.py",
			"from setuptools import setup\nimport os\n"
			"setup(package_dir={'': os.path.join('build', 'lib')})\n",
		),
		("setup.cfg", "[options]\npackage_dir =\n    = build/lib\n"),
		("pyproject.toml", '[tool.setuptools.package-dir]\n"" = "build/lib"\n'),
	],
)
def test_setuptools_source_under_build_changes_runtime_key(
	tmp_path: Path, config: str, declaration: str
) -> None:
	manifest = load_manifest(Path(__file__).parent / "fixtures" / "valid")
	component = replace(manifest.python[0], dependency_inputs=("requirements.txt",))
	(tmp_path / "requirements.txt").write_text("./pkg\n", encoding="utf-8")
	project = tmp_path / "pkg"
	source = project / "build/lib/module.py"
	source.parent.mkdir(parents=True)
	(project / "pyproject.toml").write_text(
		'[build-system]\nrequires = ["setuptools"]\nbuild-backend = "setuptools.build_meta"\n',
		encoding="utf-8",
	)
	(project / config).write_text(declaration, encoding="utf-8")
	source.write_bytes(b"value = 1")
	manager = RuntimeManager(tmp_path / "cache")
	before = manager.path_for(tmp_path, runtime_identity(tmp_path, manifest, component))
	source.write_bytes(b"value = 2")
	assert manager.path_for(tmp_path, runtime_identity(tmp_path, manifest, component)) != before


def test_legacy_setuptools_outputs_do_not_invalidate_installation(
	tmp_path: Path, short_runtime_cache: Path
) -> None:
	manifest = load_manifest(Path(__file__).parent / "fixtures" / "valid")
	component = replace(manifest.python[0], dependency_inputs=("pyproject.toml",))
	(tmp_path / "pyproject.toml").write_text(
		'[build-system]\nrequires = ["setuptools", "build"]\n'
		'build-backend = "setuptools.build_meta:__legacy__"\n',
		encoding="utf-8",
	)
	source = tmp_path / "package.py"
	source.write_bytes(b"value = 1")
	manager = RuntimeManager(short_runtime_cache)

	def build(_python: Path, root: Path, _inputs: tuple[str, ...]) -> None:
		(root / "package.egg-info").mkdir()
		(root / "package.egg-info/PKG-INFO").write_bytes(b"Name: package")
		(root / "build/lib").mkdir(parents=True)
		(root / "build/lib/package.py").write_bytes(source.read_bytes())

	ready = manager.ensure(tmp_path, manifest, component, install=build)
	assert ready.current
	assert manager.ensure(tmp_path, manifest, component, install=build) == ready
	source.write_bytes(b"value = 2")
	assert not manager.inspect(tmp_path, runtime_identity(tmp_path, manifest, component)).current
