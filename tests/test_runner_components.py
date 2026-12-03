"""Related behavior tests."""

from __future__ import annotations

import shutil
import sys
import time
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest
from runner_operation_fixtures import (
	isolate_runner_unit_tests_from_host_gate_slots,
	use_long_windows_staging_limit_for_gate_temp_workspace,
)
from test_runner import (
	FIXTURES,
	_fake_candidate_snapshot,
)

from quality_gate import runner
from quality_gate.distribution import ExternalTool, ReleaseFile, ReleaseManifest

UNCHECKED_EXIT = 2


def test_check_skips_local_admission_in_ci(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
	monkeypatch.setattr(runner, "running_in_ci", lambda: True)
	monkeypatch.setattr(
		runner,
		"gate_admission",
		lambda: pytest.fail("CI must not wait on the local queue"),
	)
	monkeypatch.setattr(runner, "temporary_workspace", lambda _root, **_kwargs: nullcontext())
	monkeypatch.setattr(runner, "candidate_snapshot", _fake_candidate_snapshot)
	passed = runner.Verdict(
		(runner.CheckResult("ci.fixture", runner.Status.PASSED, "CI check completed"),)
	)
	monkeypatch.setattr(runner, "_check_snapshot", lambda *_args, **_kwargs: passed)

	assert runner._run_snapshot(tmp_path) == passed


def test_ruff_children_receive_a_bounded_worker_environment(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	monkeypatch.delenv(runner.RUFF_THREADS_ENV, raising=False)
	actual_run = runner.run
	observed: list[str] = []

	def inspect_child_environment(
		_command: list[str],
		root: Path,
		environment: dict[str, str],
		*,
		timeout: float | None = None,
	) -> str:
		assert timeout is not None and timeout > 0
		output = actual_run(
			[
				sys.executable,
				"-c",
				"import os; print(os.environ.get('RAYON_NUM_THREADS', 'unset'))",
			],
			root,
			environment,
			timeout=timeout,
		)
		observed.append(output.strip())
		return output

	monkeypatch.setattr(runner, "run", inspect_child_environment)
	base_environment = runner._safe_environment("quality-gate-temporary")
	deadline = time.monotonic() + 30
	executed, errors, _outputs = runner._execute_commands(
		tmp_path,
		base_environment,
		[
			("python.component_1.ruff", ["ruff", "check"], 10),
			("python.component_1.format", ["ruff", "format"], 10),
			("python.component_1.mypy", ["mypy"], 10),
		],
		10,
		deadline,
	)

	assert executed == [
		"python.component_1.ruff",
		"python.component_1.format",
		"python.component_1.mypy",
	]
	assert errors == []
	assert observed == ["4", "4", "unset"]


def test_ruff_worker_override_is_validated_and_applied_only_to_ruff(
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	monkeypatch.setenv(runner.RUFF_THREADS_ENV, "8")
	assert runner._ruff_environment({}) == {"RAYON_NUM_THREADS": "8"}
	for invalid in ("0", "65", "-1", "many"):
		monkeypatch.setenv(runner.RUFF_THREADS_ENV, invalid)
		with pytest.raises(runner.QualityGateError, match=runner.RUFF_THREADS_ENV):
			runner._ruff_environment({})


def test_missing_external_tool_is_unchecked(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	root = shutil.copytree(FIXTURES / "valid", tmp_path / "repository")
	(root / "app/main.py").write_text("VALUE = 1\n", encoding="utf-8")
	missing_tool = root / "missing-ruff"
	prepared = SimpleNamespace(
		policy_root=runner.POLICY_DIR.parent.parent,
		release_manifest=ReleaseManifest(
			"v2.0.0",
			(ReleaseFile("quality_gate.whl", "a" * 64),),
			(ExternalTool("ruff", "0.15.12", missing_tool.name, "b" * 64),),
		),
		runtimes=(SimpleNamespace(python=Path(sys.executable), current=True),),
	)

	monkeypatch.setattr(runner, "prepare", lambda *args, **kwargs: prepared)
	monkeypatch.setattr(runner, "candidate_snapshot", _fake_candidate_snapshot)

	verdict = runner.check(root)

	ruff = next(
		result for result in verdict.results if result.check_id == "python.component_1.ruff"
	)
	assert ruff.status is runner.Status.UNCHECKED
	assert verdict.exit_code == runner.EXIT_UNCHECKED


def test_format_uses_only_explicit_paths(monkeypatch: pytest.MonkeyPatch) -> None:
	root = FIXTURES / "valid"
	calls: list[list[str]] = []
	environments: list[dict[str, str]] = []
	monkeypatch.setenv(runner.RUFF_THREADS_ENV, "8")
	monkeypatch.setattr(
		runner,
		"prepare",
		lambda *args, **kwargs: SimpleNamespace(
			policy_root=runner.POLICY_DIR.parent.parent,
			runtimes=(SimpleNamespace(python=Path(sys.executable), current=True),),
		),
	)
	monkeypatch.setattr(
		runner, "temporary_directory", lambda root: nullcontext("test-temporary-directory")
	)

	def record_run(
		command: list[str], root: Path, environment: dict[str, str], *, timeout: float
	) -> None:
		calls.append(command)
		environments.append(environment)

	monkeypatch.setattr(runner, "run", record_run)

	runner.format_paths(root, ("app",))

	assert len(calls) == 1
	assert calls[0][calls[0].index("format") + 1] == "--config"
	assert calls[0][-1] == "app"
	assert "--check" not in calls[0]
	assert "RAYON_NUM_THREADS" not in environments[0]


def test_policy_access_error_is_unchecked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
	root = shutil.copytree(FIXTURES / "valid", tmp_path / "repository")
	monkeypatch.setattr(runner, "candidate_snapshot", _fake_candidate_snapshot)

	def fail_prepare(*args: object, **kwargs: object) -> None:
		raise PermissionError("cache is inaccessible")

	monkeypatch.setattr(
		runner,
		"prepare",
		fail_prepare,
	)

	verdict = runner.check(root)

	policy = next(result for result in verdict.results if result.check_id == "runtime.policy")
	assert policy.status is runner.Status.UNCHECKED
	documents = next(
		result for result in verdict.results if result.check_id == "manifest.documents"
	)
	assert documents.status is runner.Status.PASSED
	python_checks = [
		result
		for result in verdict.results
		if result.check_id.startswith("python.component_")
		and result.check_id != "python.component_1.environment_examples"
	]
	environment = next(
		result
		for result in verdict.results
		if result.check_id == "python.component_1.environment_examples"
	)
	assert environment.status is runner.Status.NOT_APPLICABLE
	assert python_checks
	assert all(result.status is runner.Status.UNCHECKED for result in python_checks)
	assert all(
		result.telemetry is not None and result.telemetry.disposition == "not-run"
		for result in python_checks
	)
	assert verdict.exit_code == runner.EXIT_UNCHECKED


def test_workspace_failure_reports_only_the_unavailable_workspace(
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	root = FIXTURES / "valid"

	def fail_workspace(_root: Path, **_kwargs: object) -> object:
		raise runner.TemporaryWorkspaceError("repository temp directory is unavailable")

	monkeypatch.setattr(runner, "temporary_workspace", fail_workspace)

	verdict = runner._run_snapshot(root)

	assert verdict.exit_code == runner.EXIT_UNCHECKED
	assert [result.check_id for result in verdict.results] == ["temporary.workspace"]
	assert verdict.results[0].status is runner.Status.UNCHECKED


def test_test_free_component_has_no_gate_test_result(
	tmp_path: Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	root = shutil.copytree(FIXTURES / "valid", tmp_path / "repository")
	monkeypatch.setattr(runner, "candidate_snapshot", _fake_candidate_snapshot)
	monkeypatch.setattr(
		runner,
		"prepare",
		lambda *args, **kwargs: SimpleNamespace(
			policy_root=runner.POLICY_DIR.parent.parent,
			runtimes=(SimpleNamespace(python=Path(sys.executable), current=True),),
		),
	)
	monkeypatch.setattr(runner, "run", lambda *args, **kwargs: None)
	monkeypatch.setattr(
		runner, "temporary_directory", lambda root: nullcontext("test-temporary-directory")
	)

	verdict = runner.check(root)

	assert not any(result.check_id.endswith(".pytest") for result in verdict.results)


def test_missing_test_path_is_unchecked_without_hiding_other_checks(
	tmp_path: Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	root = shutil.copytree(FIXTURES / "missing-test-path", tmp_path / "repository")
	monkeypatch.setattr(runner, "gate_admission", lambda: nullcontext())
	monkeypatch.setattr(runner, "candidate_snapshot", _fake_candidate_snapshot)
	monkeypatch.setattr(
		runner,
		"prepare",
		lambda *args, **kwargs: SimpleNamespace(
			policy_root=runner.POLICY_DIR.parent.parent,
			runtimes=(SimpleNamespace(python=Path(sys.executable), current=True),),
		),
	)
	monkeypatch.setattr(runner, "run", lambda *args, **kwargs: None)
	monkeypatch.setattr(
		runner, "temporary_directory", lambda root: nullcontext("test-temporary-directory")
	)

	verdict = runner.check(root)

	missing = next(
		result for result in verdict.results if result.check_id == "python.component_1.test_path_1"
	)
	assert missing.status is runner.Status.UNCHECKED
	assert missing.telemetry is not None
	assert missing.telemetry.scope == "missing-tests"
	assert missing.telemetry.disposition == "executed"
	assert any(result.check_id == "python.component_1.ruff" for result in verdict.results)


def test_component_runtime_failure_does_not_hide_other_components(
	tmp_path: Path,
	monkeypatch: pytest.MonkeyPatch,
	capsys: pytest.CaptureFixture[str],
) -> None:
	root = shutil.copytree(FIXTURES / "multi-component", tmp_path / "repository")
	monkeypatch.setattr(runner, "candidate_snapshot", _fake_candidate_snapshot)
	monkeypatch.setattr(
		runner,
		"prepare",
		lambda *args, **kwargs: SimpleNamespace(
			policy_root=runner.POLICY_DIR.parent.parent,
			runtimes=(
				SimpleNamespace(python=None, current=False, reason="runtime is missing"),
				SimpleNamespace(python=Path(sys.executable), current=True),
			),
		),
	)
	monkeypatch.setattr(runner, "run", lambda *args, **kwargs: None)
	monkeypatch.setattr(
		runner, "temporary_directory", lambda root: nullcontext("test-temporary-directory")
	)

	verdict = runner.check(root, profile=True)

	assert verdict.exit_code == UNCHECKED_EXIT
	assert "component runtime is unavailable" in capsys.readouterr().out
	assert any(
		result.check_id == "python.component_1.runtime" and result.status is runner.Status.UNCHECKED
		for result in verdict.results
	)
	assert any(
		result.check_id == "python.component_2.ruff" and result.status is runner.Status.PASSED
		for result in verdict.results
	)


__all__ = [
	"annotations",
	"shutil",
	"sys",
	"time",
	"nullcontext",
	"Path",
	"SimpleNamespace",
	"pytest",
	"isolate_runner_unit_tests_from_host_gate_slots",
	"use_long_windows_staging_limit_for_gate_temp_workspace",
	"FIXTURES",
	"runner",
	"ExternalTool",
	"ReleaseFile",
	"ReleaseManifest",
	"test_check_skips_local_admission_in_ci",
	"test_ruff_children_receive_a_bounded_worker_environment",
	"test_ruff_worker_override_is_validated_and_applied_only_to_ruff",
	"test_missing_external_tool_is_unchecked",
	"test_format_uses_only_explicit_paths",
	"test_policy_access_error_is_unchecked",
	"test_workspace_failure_reports_only_the_unavailable_workspace",
	"test_test_free_component_has_no_gate_test_result",
	"test_missing_test_path_is_unchecked_without_hiding_other_checks",
	"test_component_runtime_failure_does_not_hide_other_components",
]


def test_ruff_batch_deadline_retains_completed_failure(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	from quality_gate.operation import GateOperation, OperationTimeoutError

	calls = 0

	def controlled_process(
		_command: list[str], _root: Path, _environment: dict[str, str], *, timeout: float
	) -> None:
		nonlocal calls
		assert timeout > 0
		calls += 1
		if calls == 1:
			raise runner.QualityGateError("late.py: F821", check_id="runtime.command", exit_code=1)
		raise OperationTimeoutError("controlled overall deadline")

	monkeypatch.setattr(runner, "run", controlled_process)
	command = [
		"ruff",
		"check",
		"--config",
		"ruff.toml",
		*[f"module_{i:04d}_{'x' * 50}.py" for i in range(700)],
	]
	with GateOperation(tmp_path, "check") as operation:
		with pytest.raises(OperationTimeoutError, match="controlled overall deadline"):
			runner._execute_commands(
				tmp_path,
				{"RUFF_CACHE_DIR": str(tmp_path)},
				[("python.component_1.ruff", command, 30)],
				30,
				time.monotonic() + 30,
			)
		assert operation.results[0].status is runner.Status.FAILED
		assert "F821" in repr(operation.results[0].findings)
