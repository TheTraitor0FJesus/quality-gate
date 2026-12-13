from __future__ import annotations

from typing import Literal

from . import runner as _runner


def _snapshot_failure_stage(operation: _runner.GateOperation) -> str:
	return (
		"candidate.snapshot-validation"
		if operation.last_completed_stage == "candidate.checks"
		else "candidate.snapshot"
	)


def _record_snapshot_failure(
	operation: _runner.GateOperation,
	error: _runner.SnapshotError,
	mode: Literal["check", "audit", "product"],
) -> None:
	stage = _runner._snapshot_failure_stage(operation)
	if _runner.time.monotonic() >= operation.deadline:
		operation.current_stage = stage
		operation.interrupted_stage = stage
		try:
			operation.remaining()
		except _runner.OperationTimeoutError as timeout:
			raise timeout from error
	operation.mark_incomplete(
		stage,
		"candidate snapshot construction or validation did not complete",
	)
	operation.record_unmeasured_result(
		_runner._error_result(
			_runner.QualityGateError(
				error.message,
				check_id="candidate.snapshot",
				exit_code=_runner.EXIT_UNCHECKED,
				recovery_action=f"restore a stable supported Git index and run {mode} again",
			)
		),
		scope="staged Git index and blob materialization",
	)


def _record_workspace_failure(
	operation: _runner.GateOperation, error: _runner.TemporaryWorkspaceError
) -> None:
	if _runner.time.monotonic() >= operation.deadline:
		operation.current_stage = "temporary.workspace"
		operation.interrupted_stage = "temporary.workspace"
		try:
			operation.remaining()
		except _runner.OperationTimeoutError as timeout:
			raise timeout from error
	operation.mark_incomplete(
		"temporary.workspace",
		"temporary workspace ownership or cleanup transfer did not complete",
	)
	operation.record_unmeasured_result(
		_runner._error_result(
			_runner.QualityGateError(
				str(error),
				check_id="temporary.workspace",
				exit_code=_runner.EXIT_UNCHECKED,
				recovery_action=(
					"restore a writable repository temp directory and retry the quality gate"
				),
			)
		),
		scope="repository temporary workspace",
	)
