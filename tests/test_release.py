"""Public tests for the self-hosted release controller."""

from __future__ import annotations

import os
import sys
import time
from contextlib import AbstractContextManager
from pathlib import Path
from typing import cast

import conftest
import pytest
from release_test_support import make_artifact, make_source

import quality_gate.release as release
from quality_gate.release import (
	WINDOWS_MAX_WORKSPACE_PATH_CHARS,
	ReleaseControllerError,
	verify_product_candidate,
	verify_release_candidate,
)


def test_release_controller_accepts_a_verified_self_host_candidate(tmp_path: Path) -> None:
	make_source(tmp_path)
	(tmp_path / ".release" / "notes.md").write_text(
		"Общий механизм публикации. Существующие форматы пакетов сохраняются.\n", encoding="utf-8"
	)
	candidate = verify_release_candidate(tmp_path, make_artifact(tmp_path))

	assert candidate.version == "v2.0.0"
	assert candidate.manifest.wheel is not None


def test_product_verification_does_not_authorize_an_unready_release(tmp_path: Path) -> None:
	make_source(tmp_path)
	(tmp_path / ".release" / "notes.md").write_text("", encoding="utf-8")
	artifact = make_artifact(tmp_path)
	assert verify_product_candidate(tmp_path, artifact).manifest.wheel is not None
	with pytest.raises(ReleaseControllerError, match="release notes"):
		verify_release_candidate(tmp_path, artifact)


def test_workspace_parent_also_selects_the_external_release_cache(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	make_source(tmp_path)
	artifact = make_artifact(tmp_path)
	cache_parent = tmp_path.parent
	selected_parents: list[Path | str | None] = []
	original = release.release_cache_environment

	def observe_cache_parent(
		root: Path,
		environment: dict[str, str],
		*,
		cache_parent: Path | str | None = None,
	) -> AbstractContextManager[tuple[Path, dict[str, str]]]:
		selected_parents.append(cache_parent)
		return original(root, environment, cache_parent=cache_parent)

	monkeypatch.setattr(release, "release_cache_environment", observe_cache_parent)
	monkeypatch.setattr(release, "_execute_artifact_gate", lambda *args, **kwargs: None)
	verify_product_candidate(tmp_path, artifact, workspace_parent=cache_parent)

	assert selected_parents == [cache_parent]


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

	def preflight_then_release() -> None:
		conftest._preflight_release_test_paths(cast(pytest.Session, session))
		release_action.touch()

	with pytest.raises(pytest.UsageError, match="before test execution"):
		preflight_then_release()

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

	conftest._preflight_release_test_paths(cast(pytest.Session, session))

	assert names == ["candidate"]
	assert item.stash[conftest._RELEASE_CANDIDATE_PATH] == candidate
	assert candidate.is_dir()


@pytest.mark.skipif(os.name != "nt", reason="Windows release workspace path check only")
def test_release_controller_rejects_long_final_path_before_artifact_actions(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	make_source(tmp_path)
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
		verify_release_candidate(tmp_path, make_artifact(tmp_path))

	assert not marker.exists()


def test_release_controller_rejects_an_unavailable_workspace_parent(tmp_path: Path) -> None:
	make_source(tmp_path)

	with pytest.raises(ReleaseControllerError, match="workspace parent"):
		verify_release_candidate(
			tmp_path,
			make_artifact(tmp_path),
			workspace_parent=tmp_path / "missing-workspace-parent",
		)


def test_release_controller_executes_the_verified_wheel(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	make_source(tmp_path)
	marker = tmp_path / "release-probe.txt"
	cache_marker = tmp_path / "release-cache-root.txt"
	monkeypatch.setenv("QUALITY_GATE_RELEASE_PROBE", str(marker))
	monkeypatch.setenv("QUALITY_GATE_RELEASE_CACHE_MARKER", str(cache_marker))
	monkeypatch.setenv("QUALITY_GATE_RELEASE_EXPECT_ROOT", str(tmp_path))

	verify_release_candidate(tmp_path, make_artifact(tmp_path))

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
	make_source(tmp_path, version="2.2.0", policy_release="v2.1.0")
	marker = tmp_path / "release-probe.txt"
	monkeypatch.setenv("QUALITY_GATE_RELEASE_PROBE", str(marker))
	monkeypatch.setenv("QUALITY_GATE_RELEASE_EXPECT_ROOT", str(tmp_path))

	candidate = verify_release_candidate(tmp_path, make_artifact(tmp_path, version="2.2.0"))

	assert candidate.version == "v2.2.0"
	assert marker.read_text(encoding="utf-8").splitlines() == [
		"setup v2.2.0",
		"audit v2.2.0",
		"pytest v2.2.0",
	]


def test_release_controller_binds_candidate_to_product_version_not_policy_pin(
	tmp_path: Path,
) -> None:
	make_source(tmp_path, version="2.2.0", policy_release="v2.1.0")

	with pytest.raises(ReleaseControllerError, match=r"does not match product version 2.2.0"):
		verify_release_candidate(
			tmp_path,
			make_artifact(tmp_path, version="2.2.0"),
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
	make_source(tmp_path)
	marker = tmp_path / "release-probe.txt"
	monkeypatch.setenv("QUALITY_GATE_RELEASE_PROBE", str(marker))
	monkeypatch.setenv("QUALITY_GATE_RELEASE_EXPECT_ROOT", str(tmp_path))
	monkeypatch.setenv("QUALITY_GATE_RELEASE_FAIL_STAGE", stage)

	with pytest.raises(ReleaseControllerError, match=error) as failure:
		verify_release_candidate(tmp_path, make_artifact(tmp_path))

	assert marker.read_text(encoding="utf-8").splitlines() == expected_calls
	captured = capfd.readouterr()
	assert "release artifact audit diagnostic" not in captured.out
	if stage == "audit":
		assert "audit.history: failed (findings=1)" in str(failure.value)
		assert "Audit report rendered: yes" in str(failure.value)
		assert "release artifact audit diagnostic" not in str(failure.value)


@pytest.mark.parametrize(
	("audit_init_failure", "expected_exception"),
	[("import", "ImportError"), ("patch", "KeyError")],
)
def test_release_controller_reports_safe_audit_bootstrap_failures(
	tmp_path: Path,
	audit_init_failure: str,
	expected_exception: str,
) -> None:
	make_source(tmp_path)

	with pytest.raises(ReleaseControllerError) as failure:
		verify_release_candidate(
			tmp_path,
			make_artifact(tmp_path, audit_init_failure=audit_init_failure),
		)

	diagnostic = str(failure.value)
	assert f"Quality Gate audit exited before a verdict ({expected_exception})" in diagnostic
	assert "Audit report rendered: no" in diagnostic
	assert "private audit initialization marker" not in diagnostic
	assert "audit exited without a safe diagnostic record" not in diagnostic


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
	make_source(tmp_path)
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
		verify_release_candidate(tmp_path, make_artifact(tmp_path))


def test_release_controller_rejects_a_corrupt_artifact(tmp_path: Path) -> None:
	make_source(tmp_path)
	artifact = make_artifact(tmp_path)
	wheel = next(artifact.glob("*.whl"))
	wheel.write_bytes(b"tampered wheel")

	with pytest.raises(ReleaseControllerError, match="checksum"):
		verify_release_candidate(tmp_path, artifact)


def test_release_controller_rejects_an_uninstallable_wheel(tmp_path: Path) -> None:
	make_source(tmp_path)

	with pytest.raises(ReleaseControllerError, match="self-host"):
		verify_release_candidate(tmp_path, make_artifact(tmp_path, valid_wheel=False))
