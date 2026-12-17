"""Snapshot budgeting and operation-boundary tests."""

from __future__ import annotations

from contextlib import AbstractContextManager, nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_runner import FIXTURES

from quality_gate.core import contracts
from quality_gate.environments import admission
from quality_gate.execution import runner, runner_domain, runner_process
from quality_gate.process import operation as operation_module
from quality_gate.process import snapshot, temp_workspace
from quality_gate.process.operation import GateOperation

EXPECTED_COMMAND_TIMEOUT_SECONDS = 17
EXPECTED_GATE_TIMEOUT_SECONDS = 7
TIMEOUT_SNAPSHOT_SECONDS = 2
COMPLETED_SNAPSHOT_SECONDS = 5


def test_snapshot_uses_operation_deadline_cleanup_and_candidate_identity(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	observed: dict[str, object] = {}
	index_digest = b"\xab" * 32
	passed = contracts.Verdict(
		(contracts.CheckResult("operation.fixture", contracts.Status.PASSED, "check completed"),)
	)

	def fake_snapshot(root: Path, **kwargs: object) -> AbstractContextManager[SimpleNamespace]:
		operation = operation_module.current_operation()
		assert operation is not None
		observed.update(kwargs)
		observed["operation_deadline"] = operation.deadline
		observed["operation_cleanup"] = operation.register_cleanup
		return nullcontext(
			SimpleNamespace(
				root=root,
				repository_index=root / "index",
				index_identity=f"git-index-sha256:{index_digest.hex()}",
			)
		)

	monkeypatch.setattr(admission, "gate_admission", lambda: nullcontext())
	monkeypatch.setattr(
		temp_workspace, "temporary_workspace", lambda *_args, **_kwargs: nullcontext()
	)
	monkeypatch.setattr(
		runner_process,
		"_configure_operation_budget",
		lambda _root, operation: operation.configure_budget(30, 17),
	)
	monkeypatch.setattr(snapshot, "candidate_snapshot", fake_snapshot)
	monkeypatch.setattr(runner, "_check_snapshot", lambda *_args, **_kwargs: passed)

	verdict = runner._run_snapshot(tmp_path)

	assert observed["timeout_seconds"] == EXPECTED_COMMAND_TIMEOUT_SECONDS
	assert observed["deadline"] == observed["operation_deadline"]
	assert observed["register_cleanup"] == observed["operation_cleanup"]
	assert verdict.operation is not None
	assert verdict.operation.candidate == f"git-index-sha256:{index_digest.hex()}"
	assert any(stage.stage == "candidate.snapshot" for stage in verdict.operation.stages)


@pytest.mark.parametrize("snapshot_seconds", [2, 5])
def test_review_snapshot_manifest_replaces_preliminary_budget(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch, snapshot_seconds: int
) -> None:
	manifest = (FIXTURES / "no-python" / "quality-gate.toml").read_text(encoding="utf-8")
	manifest = manifest.replace(
		"gate_timeout_seconds = 600", f"gate_timeout_seconds = {snapshot_seconds}"
	)
	manifest = manifest.replace("command_timeout_seconds = 120", "command_timeout_seconds = 7")
	(tmp_path / "quality-gate.toml").write_text(manifest, encoding="utf-8")
	now = [100.0]
	monkeypatch.setattr(operation_module.time, "monotonic", lambda: now[0])
	gate = GateOperation(tmp_path, "check", cleanup_seconds=0)
	gate.configure_budget(600, 120)
	results = runner_domain._OperationResults(tmp_path)
	completed = False
	with gate:
		now[0] = 103.0
		assert runner._load_snapshot_manifest(tmp_path, results) is not None
		completed = True
	assert gate.deadline == 100.0 + snapshot_seconds
	assert gate.command_timeout_seconds == EXPECTED_GATE_TIMEOUT_SECONDS
	assert gate.timed_out == (snapshot_seconds == TIMEOUT_SNAPSHOT_SECONDS)
	assert completed == (snapshot_seconds == COMPLETED_SNAPSHOT_SECONDS)
