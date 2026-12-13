import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from test_runtime_cli import _manifest, _policy_release

from quality_gate.contracts import load_manifest
from quality_gate.distribution import PolicyCache
from quality_gate.launcher import prepare
from quality_gate.runtime import RuntimeManager, RuntimeUnavailable, runtime_identity

INTERRUPTED_INSTALL = 17
INTERRUPTED_CLEANUP = 19


def test_default_installation_uses_final_worktree_path(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "global"))
	root = tmp_path / "checkout"
	root.mkdir()
	_manifest(root)
	manifest = load_manifest(root)
	component = manifest.python[0]
	manager = RuntimeManager()
	identity = runtime_identity(root, manifest, component)
	assert not manager.inspect(root, identity).current
	assert not (root / "temp").exists()
	locations: list[Path] = []

	def install(python: Path, _root: Path, _inputs: tuple[str, ...]) -> None:
		locations.append(python)

	first = manager.ensure(root, manifest, component, install=install)
	assert first.path.is_relative_to(root / "temp")
	assert first.python and locations == [first.python]
	assert manager.ensure(root, manifest, component, install=install) == first
	assert locations == [first.python]
	assert not (tmp_path / "global").exists()
	assert (
		RuntimeManager(tmp_path / "cache")
		.path_for(root, identity)
		.is_relative_to(tmp_path / "cache")
	)


def test_unsafe_local_storage_never_falls_back(tmp_path: Path) -> None:
	_manifest(tmp_path)
	manifest = load_manifest(tmp_path)
	foreign = tmp_path / "other"
	foreign.mkdir()
	os.symlink(foreign, tmp_path / "temp")
	with pytest.raises(RuntimeUnavailable, match="unsafe"):
		RuntimeManager().ensure(tmp_path, manifest, manifest.python[0])
	assert not list(foreign.iterdir())


def test_setup_reconciles_shared_and_removed_components(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "global"))
	root = tmp_path / "project"
	root.mkdir()
	_manifest(root, (("one", "a"), ("two", "b")))
	_policy_release(tmp_path / "policy")
	cache = PolicyCache()
	cache.sync(tmp_path / "policy")
	manager = RuntimeManager()
	manifest = load_manifest(root)
	first = manifest.python[0]
	old = manager.ensure(root, replace(manifest, policy_release="v1.0.0"), first)
	ready = manager.ensure(root, manifest, first, install=lambda *_args: None)
	assert prepare(root, create_runtimes=True).runtimes == (ready, ready)
	assert not old.path.exists()
	_manifest(root, (("two", "b"),))
	assert prepare(root, create_runtimes=True).runtimes == (ready,)
	_no_components(root)
	assert not prepare(root, create_runtimes=True).runtimes
	assert not ready.path.exists()


def test_interrupted_install_is_not_ready_and_next_setup_recovers(tmp_path: Path) -> None:
	_manifest(tmp_path)
	manifest = load_manifest(tmp_path)
	manager = RuntimeManager()
	component = manifest.python[0]
	identity = runtime_identity(tmp_path, manifest, component)
	before = manager.ensure(tmp_path, replace(manifest, policy_release="v1.0.0"), component)
	script = """
import os, sys
from pathlib import Path
from quality_gate.contracts import load_manifest
from quality_gate.runtime import RuntimeManager
root = Path(sys.argv[1])
manifest = load_manifest(root)
RuntimeManager().ensure(root, manifest, manifest.python[0], install=lambda *_: os._exit(17))
"""
	result = subprocess.run([sys.executable, "-c", script, str(tmp_path)], check=False, timeout=30)
	assert result.returncode == INTERRUPTED_INSTALL
	assert not manager.inspect(tmp_path, identity).current
	assert before.intact()
	assert manager.ensure(tmp_path, manifest, component, lock_timeout_seconds=0).current


def test_gate_holds_runtime_until_cleanup(tmp_path: Path) -> None:
	from quality_gate.distribution import DistributionError
	from quality_gate.operation import GateOperation

	_manifest(tmp_path)
	manifest = load_manifest(tmp_path)
	component = manifest.python[0]
	manager = RuntimeManager()
	ready = manager.ensure(tmp_path, manifest, component)
	replacement = replace(manifest, policy_release="v3.0.0")
	with GateOperation(tmp_path, "check"):
		assert manager.inspect(tmp_path, runtime_identity(tmp_path, manifest, component)).current
		with pytest.raises(DistributionError, match="locked"):
			manager.ensure(tmp_path, replacement, component, lock_timeout_seconds=0)
		assert ready.intact()
	assert manager.ensure(tmp_path, replacement, component, lock_timeout_seconds=0).current


def _no_components(root: Path) -> None:
	_manifest(root, ())
	config = root / "quality-gate.toml"
	config.write_text(config.read_text().replace(', "python"', ""), encoding="utf-8")


@pytest.mark.parametrize("damage", ["signature", "symlink", "replacement", "permissions"])
def test_cleanup_refuses_ambiguous_or_inaccessible_state(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch, damage: str
) -> None:
	monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "global"))
	_policy_release(tmp_path / "policy")
	PolicyCache().sync(tmp_path / "policy")
	_manifest(tmp_path)
	manifest = load_manifest(tmp_path)
	manager = RuntimeManager()
	ready = manager.ensure(tmp_path, manifest, manifest.python[0], install=lambda *_args: None)
	sentinel = tmp_path / "foreign"
	sentinel.mkdir()
	marker = sentinel / "keep"
	marker.write_bytes(b"untouched")
	if damage == "signature":
		os.setxattr(ready.path, "user.quality-gate.runtime", b"{}")
	elif damage == "symlink":
		ready.path.rename(tmp_path / "saved")
		ready.path.symlink_to(sentinel, target_is_directory=True)
	elif damage == "replacement":
		parent = ready.path.parent
		parent.rename(tmp_path / "saved")
		parent.mkdir()
		sentinel.rename(ready.path)
		marker = ready.path / "keep"
	else:
		ready.path.chmod(0o500)
	_no_components(tmp_path)
	try:
		for _ in range(2):
			with pytest.raises(RuntimeUnavailable, match="ownership and permissions"):
				prepare(tmp_path, create_runtimes=True)
			assert marker.read_bytes() == b"untouched"
			assert list(ready.path.parent.glob("env-*")) == [ready.path]
	finally:
		if damage == "permissions":
			ready.path.chmod(0o700)
	if damage == "permissions":
		prepare(tmp_path, create_runtimes=True)
		assert not ready.path.exists()


def test_killed_cleanup_resumes_without_touching_siblings(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "global"))
	_policy_release(tmp_path / "policy")
	PolicyCache().sync(tmp_path / "policy")
	_manifest(tmp_path)
	manifest = load_manifest(tmp_path)
	manager = RuntimeManager()
	ready = manager.ensure(tmp_path, manifest, manifest.python[0], install=lambda *_args: None)
	marker = ready.path.parent / "notes"
	marker.write_bytes(b"preserve")
	_no_components(tmp_path)
	script = """
import os, sys
from pathlib import Path
from quality_gate.launcher import prepare
def interrupt(event, args):
    if event == 'os.rmdir' and args[0] == sys.argv[2]:
        os._exit(19)
sys.addaudithook(interrupt)
prepare(Path(sys.argv[1]), create_runtimes=True)
"""
	result = subprocess.run(
		[sys.executable, "-c", script, str(tmp_path), ready.path.name], check=False, timeout=30
	)
	assert result.returncode == INTERRUPTED_CLEANUP
	assert ready.path.exists() and not ready.intact()
	prepare(tmp_path, create_runtimes=True)
	assert not ready.path.exists()
	assert marker.read_bytes() == b"preserve"


def test_release_cache_is_scoped_to_qualification_checkout(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	from quality_gate.release_audit import release_cache_environment

	root = tmp_path / "checkout"
	root.mkdir()
	_manifest(root)
	manifest = load_manifest(root)
	first = manifest.python[0]
	development = RuntimeManager().ensure(root, manifest, first)
	with release_cache_environment(root, {}, cache_parent=tmp_path) as (cache_root, environment):
		for key, value in environment.items():
			monkeypatch.setenv(key, value)
		manager = RuntimeManager()
		assert not manager.inspect(root, runtime_identity(root, manifest, first)).current
		isolated = manager.ensure(root, manifest, first)
		assert isolated.path.is_relative_to(cache_root)
		assert manager.namespace(tmp_path).is_relative_to(tmp_path / "temp")
		assert (
			RuntimeManager(cache_root / "quality-gate")
			.inspect(root, runtime_identity(root, manifest, first))
			.current
		)
	assert not isolated.path.exists()
	assert development.intact()
