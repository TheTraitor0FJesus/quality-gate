from __future__ import annotations

import time
from typing import Literal

from ..process.operation import GateOperation, OperationTimeoutError
from ..process.snapshot import SnapshotError
from ..process.temp_workspace import TemporaryWorkspaceError
from .runner_domain import EXIT_UNCHECKED, QualityGateError
from .runner_process import _error_result


def _snapshot_failure_stage(operation: GateOperation) -> str:
	return (
		"candidate.snapshot-validation"
		if operation.last_completed_stage == "candidate.checks"
		else "candidate.snapshot"
	)


def _record_snapshot_failure(
	operation: GateOperation,
	error: SnapshotError,
	mode: Literal["check", "audit", "product"],
) -> None:
	stage = _snapshot_failure_stage(operation)
	if time.monotonic() >= operation.deadline:
		operation.current_stage = stage
		operation.interrupted_stage = stage
		try:
			operation.remaining()
		except OperationTimeoutError as timeout:
			raise timeout from error
	operation.mark_incomplete(
		stage,
		"candidate snapshot construction or validation did not complete",
	)
	operation.record_unmeasured_result(
		_error_result(
			QualityGateError(
				error.message,
				check_id="candidate.snapshot",
				exit_code=EXIT_UNCHECKED,
				recovery_action=f"restore a stable supported Git index and run {mode} again",
			)
		),
		scope="staged Git index and blob materialization",
	)


def _record_workspace_failure(operation: GateOperation, error: TemporaryWorkspaceError) -> None:
	if time.monotonic() >= operation.deadline:
		operation.current_stage = "temporary.workspace"
		operation.interrupted_stage = "temporary.workspace"
		try:
			operation.remaining()
		except OperationTimeoutError as timeout:
			raise timeout from error
	operation.mark_incomplete(
		"temporary.workspace",
		"temporary workspace ownership or cleanup transfer did not complete",
	)
	operation.record_unmeasured_result(
		_error_result(
			QualityGateError(
				str(error),
				check_id="temporary.workspace",
				exit_code=EXIT_UNCHECKED,
				recovery_action=(
					"restore a writable repository temp directory and retry the quality gate"
				),
			)
		),
		scope="repository temporary workspace",
	)
