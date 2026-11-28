"""Public tests for the self-hosted release controller."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest

import conftest
import quality_gate.release as release
from quality_gate.release import (
	WINDOWS_MAX_WORKSPACE_PATH_CHARS,
	ReleaseControllerError,
	verify_product_candidate,
	verify_release_candidate,
)
from quality_gate.release_contract import (
	UNIFIED_RELEASE_DEPENDENCIES,
	UNIFIED_RELEASE_PLATFORM_TOOL_PATHS,
	UNIFIED_RELEASE_POLICY_FILES,
	UNIFIED_RELEASE_TOOLS,
	supports_unified_inventory,
)


def _source(
	root: Path,
	version: str = "2.0.0",
	*,
	policy_release: str | None = None,
) -> None:
	selected_policy_release = policy_release or f"v{version}"
	(root / "AGENTS.md").write_text("contract\n", encoding="utf-8")
	(root / ".release").mkdir()
	(root / ".release" / "version.toml").write_text(f'version = "{version}"\n', encoding="utf-8")
	(root / ".release" / "notes.md").write_text(
		f"""# Quality Gate v{version}

Version: {version}
Impact: MAJOR
Changes: release controller fixture.
Required adaptation: fixture only.

## Interface
fixture

## Integrations
fixture

## Configuration
fixture

## Persisted data
fixture

## Delivery/runtime
fixture
""",
		encoding="utf-8",
	)
	(root / "quality_gate").mkdir()
	(root / "quality_gate" / "__init__.py").write_text(
		f'__version__ = "{version}"\n', encoding="utf-8"
	)
	(root / "pyproject.toml").write_text(
		f'[project]\nname = "quality-gate"\nversion = "{version}"\n',
		encoding="utf-8",
	)
	(root / "quality-gate.toml").write_text(
		f"""[quality]
schema = 2
policy_release = "{selected_policy_release}"

[repository]
name = "quality-gate"
domains = ["repository"]
required_documents = ["AGENTS.md", ".release/version.toml", ".release/notes.md"]
""",
		encoding="utf-8",
	)
	workflow = root / ".github" / "workflows" / "quality.yml"
	workflow.parent.mkdir(parents=True)
	workflow.write_text(
		"""name: Quality Gate
on:
  pull_request:
  push:
    branches: [main]
permissions: read
concurrency:
  group: quality-test
  cancel-in-progress: true
jobs:
  quality-gate:
    name: Quality Gate
    runs-on: ubuntu-latest
    timeout-minutes: 1
""",
		encoding="utf-8",
	)
	environment = os.environ.copy()
	environment["GIT_CONFIG_GLOBAL"] = str(root / "missing-global-config")
	environment["GIT_CONFIG_NOSYSTEM"] = "1"
	for arguments in (
		("init",),
		("config", "user.name", "Quality Gate Test"),
		("config", "user.email", "quality-gate@example.test"),
		("add", "."),
		("commit", "-m", "source"),
	):
		result = subprocess.run(
			["git", *arguments], cwd=root, env=environment, capture_output=True, text=True
		)
		assert result.returncode == 0, result.stderr


def _artifact(root: Path, version: str = "2.0.0", *, valid_wheel: bool = True) -> Path:
	artifact = root / "release"
	artifact.mkdir()
	wheel = artifact / f"quality_gate-{version}-py3-none-any.whl"
	files: list[tuple[str, str, bytes]] = []
	tools: list[tuple[str, str, str, bytes]] = []
	if valid_wheel:
		package = f"quality_gate-{version}.dist-info"
		with zipfile.ZipFile(wheel, "w", compression=zipfile.ZIP_DEFLATED) as archive:
			archive.writestr("quality_gate/__init__.py", f'__version__ = "{version}"\n')
			archive.writestr(
				"quality_gate/_probe.py",
				"import os\n"
				"from pathlib import Path\n"
				"def record(stage, policy_release, root, cache_dir=None):\n"
				"    expected_root = Path(os.environ.get(\n"
				'        "QUALITY_GATE_RELEASE_EXPECT_ROOT", root\n'
				"    ))\n"
				"    if Path(root).resolve() != expected_root.resolve():\n"
				"        raise SystemExit(2)\n"
				"    if cache_dir is not None:\n"
				'        cache_key = "LOCALAPPDATA" if os.name == "nt" else "XDG_CACHE_HOME"\n'
				'        expected_cache = Path(os.environ[cache_key]) / "quality-gate"\n'
				"        if Path(cache_dir).resolve() != expected_cache.resolve():\n"
				"            raise SystemExit(2)\n"
				'    marker = os.environ.get("QUALITY_GATE_RELEASE_PROBE")\n'
				"    if marker:\n"
				'        with open(marker, "a", encoding="utf-8") as stream:\n'
				'            stream.write(f"{stage} {policy_release}\\n")\n'
				'    cache_marker = os.environ.get("QUALITY_GATE_RELEASE_CACHE_MARKER")\n'
				'    if stage == "setup" and cache_marker:\n'
				'        cache_key = "LOCALAPPDATA" if os.name == "nt" else "XDG_CACHE_HOME"\n'
				'        Path(cache_marker).write_text(os.environ[cache_key], encoding="utf-8")\n'
				'    if os.environ.get("QUALITY_GATE_RELEASE_FAIL_STAGE") == stage:\n'
				'        if stage == "audit": return False\n'
				"        raise SystemExit(1)\n"
				"    return True\n",
			)
			archive.writestr(
				"quality_gate/launcher.py",
				"from ._probe import record\n"
				"def prepare_bootstrap(root, *, policy_release, cache_dir, create_runtimes):\n"
				"    if not create_runtimes:\n"
				"        raise SystemExit(2)\n"
				'    record("setup", policy_release, root, cache_dir)\n',
			)
			archive.writestr(
				"quality_gate/runner.py",
				"import os\n"
				"from pathlib import Path\n"
				"from types import SimpleNamespace\n"
				"from ._probe import record\n"
				"def _component_commands(*args, **kwargs): return []\n"
				"def _audit_result(root, policy_release, stage):\n"
				"    cache_key = 'LOCALAPPDATA' if os.name == 'nt' else 'XDG_CACHE_HOME'\n"
				"    cache_root = Path(os.environ[cache_key]).resolve()\n"
				"    repository = Path(root).resolve()\n"
				"    cache_marker = os.environ.get('QUALITY_GATE_RELEASE_CACHE_MARKER')\n"
				"    if cache_marker:\n"
				"        prepared_cache = Path(cache_marker).read_text(encoding='utf-8')\n"
				"        if Path(prepared_cache).resolve() != cache_root:\n"
				"            raise ValueError('audit cache differs from runtime setup cache')\n"
				"    if cache_root == repository or repository in cache_root.parents:\n"
				"        raise ValueError('audit native cache overlaps the repository')\n"
				"    passed = record(stage, policy_release, root)\n"
				"    results = () if passed else (SimpleNamespace(\n"
				"        check_id='audit.history',\n"
				"        status=SimpleNamespace(value='failed'),\n"
				"        findings=(object(),), omitted_findings=0\n"
				"    ),)\n"
				"    return SimpleNamespace(exit_code=0 if passed else 1, results=results)\n"
				"def bootstrap_audit(root, *, policy_release):\n"
				'    print("release artifact audit diagnostic", flush=True)\n'
				'    return _audit_result(root, policy_release, "audit")\n'
				"def bootstrap_product_audit(root, *, policy_release):\n"
				'    return _audit_result(root, policy_release, "product-audit")\n',
			)
			for module_name in (
				"release_audit.py",
				"release_diagnostics.py",
				"release_static_diagnostics.py",
				"output_redaction.py",
			):
				archive.write(
					Path(__file__).parents[1] / "quality_gate" / module_name,
					f"quality_gate/{module_name}",
				)
			archive.writestr(
				"quality_gate/pytest_ci.py",
				"import argparse\n"
				"from ._probe import record\n"
				"parser = argparse.ArgumentParser()\n"
				"parser.add_argument('--root')\n"
				"parser.add_argument('--source-sha')\n"
				"parser.add_argument('--policy-release')\n"
				"parser.add_argument('--output')\n"
				"args = parser.parse_args()\n"
				"if len(args.source_sha) != 40: raise SystemExit(2)\n"
				"record('pytest', args.policy_release, args.root)\n",
			)
			archive.writestr(
				f"{package}/METADATA",
				f"Metadata-Version: 2.1\nName: quality-gate\nVersion: {version}\n",
			)
			archive.writestr(
				f"{package}/WHEEL",
				"Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
			)
			archive.writestr(f"{package}/RECORD", "")
	else:
		wheel.write_bytes(b"not a wheel")
	files.append((wheel.name, "artifact", wheel.read_bytes()))
	if supports_unified_inventory(f"v{version}"):
		files.extend(
			(
				f"{name}-{dependency_version}-py3-none-any.whl",
				"dependency",
				f"dependency:{name}".encode(),
			)
			for name, dependency_version in UNIFIED_RELEASE_DEPENDENCIES.items()
		)
		files.extend(
			(path, "policy", f"policy:{path}".encode()) for path in UNIFIED_RELEASE_POLICY_FILES
		)
		platform = "windows" if os.name == "nt" else "linux"
		for name, tool_version in UNIFIED_RELEASE_TOOLS.items():
			if name in {"gitleaks", "biome"}:
				path = UNIFIED_RELEASE_PLATFORM_TOOL_PATHS[platform][name]
			else:
				path = f"{name}-{tool_version}-py3-none-any.whl"
			tools.append((name, tool_version, path, f"tool:{name}".encode()))
	manifest = ["[release]", f'version = "v{version}"', ""]
	for path, kind, content in files:
		file_path = artifact / path
		file_path.parent.mkdir(parents=True, exist_ok=True)
		file_path.write_bytes(content)
		manifest.extend(
			[
				"[[release.files]]",
				f'path = "{path}"',
				f'sha256 = "{hashlib.sha256(content).hexdigest()}"',
				f'kind = "{kind}"',
				"",
			]
		)
	for name, tool_version, path, content in tools:
		file_path = artifact / path
		file_path.parent.mkdir(parents=True, exist_ok=True)
		file_path.write_bytes(content)
		manifest.extend(
			[
				"[[release.tools]]",
				f'name = "{name}"',
				f'version = "{tool_version}"',
				f'path = "{path}"',
				f'sha256 = "{hashlib.sha256(content).hexdigest()}"',
				"",
			]
		)
	(artifact / "release.toml").write_text("\n".join(manifest), encoding="utf-8")
	return artifact


def test_release_controller_accepts_a_verified_self_host_candidate(tmp_path: Path) -> None:
	_source(tmp_path)
	(tmp_path / ".release" / "notes.md").write_text(
		"Общий механизм публикации. Существующие форматы пакетов сохраняются.\n", encoding="utf-8"
	)
	candidate = verify_release_candidate(tmp_path, _artifact(tmp_path))

	assert candidate.version == "v2.0.0"
	assert candidate.manifest.wheel is not None


def test_product_verification_does_not_authorize_an_unready_release(tmp_path: Path) -> None:
	_source(tmp_path)
	(tmp_path / ".release" / "notes.md").write_text("", encoding="utf-8")
	artifact = _artifact(tmp_path)
	assert verify_product_candidate(tmp_path, artifact).manifest.wheel is not None
	with pytest.raises(ReleaseControllerError, match="release notes"):
		verify_release_candidate(tmp_path, artifact)


def test_provider_release_path_preflight_stops_before_release_test_actions(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	from types import SimpleNamespace

	def reject_release_workspace() -> Path:
		raise ReleaseControllerError("release workspace path is too long")

	monkeypatch.setattr(conftest, "_default_release_workspace", reject_release_workspace)
	item = SimpleNamespace(
		name="test_release_path_preflight",
		path=Path(conftest.__file__).with_name("test_release.py"),
		fixturenames=("tmp_path",),
	)
	factory = SimpleNamespace(getbasetemp=lambda: tmp_path)
	session = SimpleNamespace(items=(item,), config=SimpleNamespace(_tmp_path_factory=factory))
	release_action = tmp_path / "release-action-ran"

	with pytest.raises(pytest.UsageError, match="before test execution"):
		conftest._preflight_release_test_paths(session)
		release_action.touch()

	assert not release_action.exists()


def test_provider_release_candidate_preflight_reuses_the_allocated_path(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	from types import SimpleNamespace

	candidate = tmp_path / "candidate0"
	names: list[str] = []

	def mktemp(basename: str) -> Path:
		names.append(basename)
		candidate.mkdir()
		return candidate

	factory = SimpleNamespace(
		getbasetemp=lambda: tmp_path,
		mktemp=mktemp,
	)
	item = SimpleNamespace(
		name="test_release_controller_audits_with_candidate_policy_when_source_pin_is_previous",
		path=Path(conftest.__file__).with_name("test_release.py"),
		fixturenames=("release_candidate_path",),
		stash={},
	)
	session = SimpleNamespace(items=(item,), config=SimpleNamespace(_tmp_path_factory=factory))
	monkeypatch.setattr(conftest, "_default_release_workspace", lambda: None)

	conftest._preflight_release_test_paths(session)

	assert names == ["candidate"]
	assert item.stash[conftest._RELEASE_CANDIDATE_PATH] == candidate
	assert candidate.is_dir()


@pytest.mark.skipif(os.name != "nt", reason="Windows release workspace path check only")
def test_release_controller_rejects_long_final_path_before_artifact_actions(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	_source(tmp_path)
	marker = tmp_path / "release-probe.txt"
	actual_length = WINDOWS_MAX_WORKSPACE_PATH_CHARS + 1
	final_path = Path("C:\\" + "x" * (actual_length - len("C:\\")))
	monkeypatch.setattr(release, "_windows_final_path", lambda _: final_path)
	monkeypatch.setenv("QUALITY_GATE_RELEASE_PROBE", str(marker))
	monkeypatch.setenv("QUALITY_GATE_RELEASE_EXPECT_ROOT", str(tmp_path))

	with pytest.raises(
		ReleaseControllerError,
		match=f"actual final path is {actual_length} characters",
	):
		verify_release_candidate(tmp_path, _artifact(tmp_path))

	assert not marker.exists()


def test_release_controller_rejects_an_unavailable_workspace_parent(tmp_path: Path) -> None:
	_source(tmp_path)

	with pytest.raises(ReleaseControllerError, match="workspace parent"):
		verify_release_candidate(
			tmp_path,
			_artifact(tmp_path),
			workspace_parent=tmp_path / "missing-workspace-parent",
		)


def test_release_controller_executes_the_verified_wheel(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	_source(tmp_path)
	marker = tmp_path / "release-probe.txt"
	cache_marker = tmp_path / "release-cache-root.txt"
	monkeypatch.setenv("QUALITY_GATE_RELEASE_PROBE", str(marker))
	monkeypatch.setenv("QUALITY_GATE_RELEASE_CACHE_MARKER", str(cache_marker))
	monkeypatch.setenv("QUALITY_GATE_RELEASE_EXPECT_ROOT", str(tmp_path))

	verify_release_candidate(tmp_path, _artifact(tmp_path))

	assert marker.read_text(encoding="utf-8").splitlines() == [
		"setup v2.0.0",
		"audit v2.0.0",
		"pytest v2.0.0",
	]
	cache_root = Path(cache_marker.read_text(encoding="utf-8")).resolve()
	assert cache_root != tmp_path.resolve()
	assert tmp_path.resolve() not in cache_root.parents


def test_release_controller_audits_with_candidate_policy_when_source_pin_is_previous(
	release_candidate_path: Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	# Leave room for wheel names beneath the nested Windows Gate cache staging.
	tmp_path = release_candidate_path
	_source(tmp_path, version="2.2.0", policy_release="v2.1.0")
	marker = tmp_path / "release-probe.txt"
	monkeypatch.setenv("QUALITY_GATE_RELEASE_PROBE", str(marker))
	monkeypatch.setenv("QUALITY_GATE_RELEASE_EXPECT_ROOT", str(tmp_path))

	candidate = verify_release_candidate(tmp_path, _artifact(tmp_path, version="2.2.0"))

	assert candidate.version == "v2.2.0"
	assert marker.read_text(encoding="utf-8").splitlines() == [
		"setup v2.2.0",
		"audit v2.2.0",
		"pytest v2.2.0",
	]


def test_release_controller_binds_candidate_to_product_version_not_policy_pin(
	tmp_path: Path,
) -> None:
	_source(tmp_path, version="2.2.0", policy_release="v2.1.0")

	with pytest.raises(ReleaseControllerError, match="does not match product version 2.2.0"):
		verify_release_candidate(
			tmp_path,
			_artifact(tmp_path, version="2.2.0"),
			version="v2.1.0",
		)


@pytest.mark.parametrize(
	("stage", "expected_calls", "error"),
	[
		("setup", ["setup v2.0.0"], "runtime setup failed"),
		("audit", ["setup v2.0.0", "audit v2.0.0"], "audit failed"),
		("pytest", ["setup v2.0.0", "audit v2.0.0", "pytest v2.0.0"], "full pytest failed"),
	],
)
def test_release_controller_rejects_a_failed_artifact_stage(
	tmp_path: Path,
	monkeypatch: pytest.MonkeyPatch,
	capfd: pytest.CaptureFixture[str],
	stage: str,
	expected_calls: list[str],
	error: str,
) -> None:
	_source(tmp_path)
	marker = tmp_path / "release-probe.txt"
	monkeypatch.setenv("QUALITY_GATE_RELEASE_PROBE", str(marker))
	monkeypatch.setenv("QUALITY_GATE_RELEASE_EXPECT_ROOT", str(tmp_path))
	monkeypatch.setenv("QUALITY_GATE_RELEASE_FAIL_STAGE", stage)

	with pytest.raises(ReleaseControllerError, match=error) as failure:
		verify_release_candidate(tmp_path, _artifact(tmp_path))

	assert marker.read_text(encoding="utf-8").splitlines() == expected_calls
	captured = capfd.readouterr()
	assert "release artifact audit diagnostic" not in captured.out
	if stage == "audit":
		assert "audit.history: failed (findings=1)" in str(failure.value)
		assert "Audit report rendered: yes" in str(failure.value)
		assert "release artifact audit diagnostic" not in str(failure.value)


def test_release_controller_preserves_redacted_pytest_failure_diagnostics(
	tmp_path: Path,
) -> None:
	test_file = tmp_path / "test_failure.py"
	secret = "ghp_exampleCredential123456789"
	test_file.write_text(
		f'def test_release_failure():\n    print("x" * 20000)\n    assert False, "{secret}"\n',
		encoding="utf-8",
	)
	evidence = tmp_path / "pytest-evidence"
	script = "\n".join(
		(
			"import json, subprocess, sys",
			"from pathlib import Path",
			"test_file, evidence = map(Path, sys.argv[1:])",
			"evidence.mkdir()",
			"result = subprocess.run([sys.executable, '-m', 'pytest', '-q', '--', str(test_file)],",
			"    cwd=test_file.parent, capture_output=True, text=True, check=False)",
			"(evidence / 'component-1.log').write_text(result.stdout + result.stderr)",
			"(evidence / 'result.json').write_text(json.dumps({",
			"    'status': 'failed', 'components': [{",
			"        'name': 'quality-gate', 'status': 'failed',",
			"        'totals': {'tests': 1, 'failures': 1, 'errors': 0, 'skipped': 0},",
			"        'log': 'component-1.log'}]}))",
			"raise SystemExit(result.returncode)",
		)
	)

	with pytest.raises(ReleaseControllerError) as error:
		release._run_release_command(
			[sys.executable, "-c", script, str(test_file), str(evidence)],
			cwd=tmp_path,
			environment=os.environ.copy(),
			deadline=time.monotonic() + 30,
			stage="full pytest",
			failure_evidence=evidence,
		)

	assert "test_release_failure" in str(error.value)
	assert "AssertionError" in str(error.value)
	assert "short test summary info" in str(error.value)
	assert "FAILED test_failure.py::test_release_failure" in str(error.value)
	assert "tests=1, failures=1" in str(error.value)
	assert "<REDACTED>" in str(error.value)
	assert secret not in str(error.value)


def test_release_controller_rejects_an_unlearned_lesson(tmp_path: Path) -> None:
	_source(tmp_path)
	lessons = tmp_path / "lessons"
	lessons.mkdir()
	(lessons / "incident.md").write_text(
		"""---
id: incident-1
status: open
incident: A defect escaped.
expected_layer: repository check
miss_cause: Coverage was missing.
adaptation:
evidence:
---
""",
		encoding="utf-8",
	)

	with pytest.raises(ReleaseControllerError, match="lessons"):
		verify_release_candidate(tmp_path, _artifact(tmp_path))


def test_release_controller_rejects_a_corrupt_artifact(tmp_path: Path) -> None:
	_source(tmp_path)
	artifact = _artifact(tmp_path)
	wheel = next(artifact.glob("*.whl"))
	wheel.write_bytes(b"tampered wheel")

	with pytest.raises(ReleaseControllerError, match="checksum"):
		verify_release_candidate(tmp_path, artifact)


def test_release_controller_rejects_an_uninstallable_wheel(tmp_path: Path) -> None:
	_source(tmp_path)

	with pytest.raises(ReleaseControllerError, match="self-host"):
		verify_release_candidate(tmp_path, _artifact(tmp_path, valid_wheel=False))
