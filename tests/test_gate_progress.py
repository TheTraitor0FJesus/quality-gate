"""Live observations are bounded, redacted and separate from machine output."""

from pathlib import Path

import pytest
from test_pytest_ci import _candidate

from quality_gate.core.contracts import CheckResult, Status
from quality_gate.process.operation import GateOperation, observe_check
from quality_gate.pytest_ci import run_tests


def test_incomplete_plan_reports_cause_and_remaining_work_once(
	tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
	with GateOperation(tmp_path, "check") as operation:
		operation.plan_checks([("repository.workflow", "scope"), ("secrets.candidate", "tree")])
		secret = "private-example"
		result = observe_check(
			"repository.workflow",
			"scope",
			lambda: CheckResult(
				"repository.workflow",
				Status.UNCHECKED,
				"invalid " + secret,
				recovery_action="restore the workflow",
				_secrets=(secret,),
			),
		)
		operation.record_unmeasured_result(result)
		operation.mark_incomplete("repository.workflow", "invalid workflow")
	output = capsys.readouterr()
	assert output.out == ""
	assert "plan: repository.workflow, secrets.candidate" in output.err
	assert output.err.count("start repository.workflow") == 1
	assert output.err.count("repository.workflow: unchecked") == 1
	assert "restore the workflow" in output.err
	assert "secrets.candidate: not-run" in output.err
	assert secret not in output.err
	assert "%" not in output.err


def test_long_operation_uses_observed_elapsed_time(capsys: pytest.CaptureFixture[str]) -> None:
	from quality_gate.process.progress import Progress

	progress = Progress()
	progress.start("candidate.snapshot", 10)
	for now in (11, 40, 41, 70):
		progress.elapsed(now)
	output = capsys.readouterr().err
	assert output.count("elapsed") == len((40, 70))
	assert "candidate.snapshot: elapsed 30s" in output
	assert "candidate.snapshot: elapsed 60s" in output


def test_independent_execution_reports_failure_without_test_output(
	tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
	prepared, sha = _candidate(tmp_path, 'def test_probe():\n    assert False, "private-example"\n')
	result = run_tests(prepared, tmp_path / "evidence", source_sha=sha)
	assert result["status"] == "failed"
	output = capsys.readouterr()
	assert not output.out
	assert "start pytest.component_1" in output.err
	assert "pytest.component_1: failed" in output.err
	assert "private-example" not in output.err


def test_every_planned_component_is_visible_once(capsys: pytest.CaptureFixture[str]) -> None:
	from quality_gate.core.contracts import MAX_TELEMETRY_TEXT
	from quality_gate.process.progress import Progress

	plan = [f"python.component_{i}.mypy" for i in range(40)]
	progress = Progress()
	progress.plan(plan)
	progress.plan(plan)
	lines = capsys.readouterr().err.splitlines()
	assert all(len(line.removeprefix("QUALITY GATE: ")) <= MAX_TELEMETRY_TEXT for line in lines)
	assert [
		check for line in lines for check in line.removeprefix("QUALITY GATE: plan: ").split(", ")
	] == plan
