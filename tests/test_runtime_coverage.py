"""Consumer dependencies cannot replace a policy's coverage pin during setup."""

from __future__ import annotations

import hashlib
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from quality_gate.core.contracts import Manifest, load_manifest
from quality_gate.environments.distribution import ExternalTool, ReleaseManifest
from quality_gate.environments.runtime import RuntimeManager, RuntimeUnavailable, runtime_identity


def _coverage_wheel(directory: Path, version: str) -> Path:
	path = directory / f"coverage-{version}-py3-none-any.whl"
	info = f"coverage-{version}.dist-info"
	with zipfile.ZipFile(path, "w") as archive:
		archive.writestr("coverage/__init__.py", f"__version__ = {version!r}\n")
		archive.writestr(
			f"{info}/METADATA", f"Metadata-Version: 2.1\nName: coverage\nVersion: {version}\n"
		)
		archive.writestr(f"{info}/WHEEL", "Wheel-Version: 1.0\nTag: py3-none-any\n")
		archive.writestr(f"{info}/RECORD", "")
	return path


@pytest.fixture
def consumer() -> Iterator[tuple[Path, Path, Manifest, RuntimeManager, ReleaseManifest]]:
	tests = Path(__file__).resolve().parent
	temporary = tests.parent / "temp"
	temporary.mkdir(exist_ok=True)
	with tempfile.TemporaryDirectory(prefix="c", dir=temporary) as directory:
		base = Path(directory)
		root, wheels = base / "r", base / "w"
		root.mkdir()
		wheels.mkdir()
		pin = _coverage_wheel(wheels, "7.17.5")
		_coverage_wheel(wheels, "7.17.4")
		manifest = load_manifest(tests / "fixtures" / "valid")
		component = replace(
			manifest.python[0],
			python_version=f"{sys.version_info.major}.{sys.version_info.minor}",
			dependency_inputs=("requirements.txt",),
		)
		manifest = replace(manifest, policy_release="v5.1.0", python=(component,))
		release = ReleaseManifest(
			"v5.1.0",
			(),
			(
				ExternalTool(
					"coverage", "7.17.5", pin.name, hashlib.sha256(pin.read_bytes()).hexdigest()
				),
			),
		)
		yield root, wheels, manifest, RuntimeManager(base / "c"), release


def _requirements(root: Path, wheels: Path, version: str) -> None:
	(root / "requirements.txt").write_text(
		f"--no-index\n--find-links {wheels.as_uri()}\ncoverage=={version}\n", encoding="utf-8"
	)


def test_setup_rejects_consumer_coverage_conflict_without_publishing_runtime(
	consumer: tuple[Path, Path, Manifest, RuntimeManager, ReleaseManifest],
) -> None:
	root, wheels, manifest, manager, release = consumer
	_requirements(root, wheels, "7.17.4")
	component = manifest.python[0]
	old_manifest = replace(manifest, policy_release="v5.0.1")
	old = manager.ensure(
		root,
		old_manifest,
		component,
		python_executable=Path(sys.executable),
		policy_root=wheels,
		release_manifest=ReleaseManifest("v5.0.1", (), ()),
	)
	assert old.current
	before = (root / "requirements.txt").read_bytes()
	with pytest.raises(RuntimeUnavailable, match=r"coverage.*7\.17\.5"):
		manager.ensure(
			root,
			manifest,
			component,
			python_executable=Path(sys.executable),
			policy_root=wheels,
			release_manifest=release,
		)
	identity = runtime_identity(root, manifest, component)
	assert not manager.inspect(root, identity).current
	assert not manager.path_for(root, identity).exists()
	assert manager.inspect(root, runtime_identity(root, old_manifest, component)).current
	assert (root / "requirements.txt").read_bytes() == before


@pytest.mark.parametrize("tamper", ["unchanged", "downgraded", "missing"])
def test_repeat_setup_checks_selected_coverage_pin(
	consumer: tuple[Path, Path, Manifest, RuntimeManager, ReleaseManifest], tamper: str
) -> None:
	root, wheels, manifest, manager, release = consumer
	_requirements(root, wheels, "7.17.5")
	component = manifest.python[0]

	current = manager.ensure(
		root,
		manifest,
		component,
		python_executable=Path(sys.executable),
		policy_root=wheels,
		release_manifest=release,
	)
	assert current.current
	assert current.python is not None
	if tamper != "unchanged":
		arguments = (
			["install", "--no-index", str(wheels / "coverage-7.17.4-py3-none-any.whl")]
			if tamper == "downgraded"
			else ["uninstall", "-y", "coverage"]
		)
		subprocess.run(
			[str(current.python), "-m", "pip", *arguments],
			check=True,
			capture_output=True,
			timeout=60,
		)
		with pytest.raises(RuntimeUnavailable, match=r"coverage.*7\.17\.5"):
			manager.ensure(
				root,
				manifest,
				component,
				python_executable=Path(sys.executable),
				policy_root=wheels,
				release_manifest=release,
			)
	else:
		assert (
			manager.ensure(
				root,
				manifest,
				component,
				python_executable=Path(sys.executable),
				policy_root=wheels,
				release_manifest=release,
			)
			== current
		)
