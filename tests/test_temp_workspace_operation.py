from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest
from test_temp_workspace import _start_workspace_script, _wait_for_workspace_marker

import quality_gate.process.temp_workspace as temp_workspace
from quality_gate.core.edit_protocol import EXIT_UNCHECKED
from quality_gate.process.operation import GateOperation
from quality_gate.process.temp_workspace import (
	TemporaryWorkspaceError,
	cleanup_handed_off_workspace,
	temporary_workspace,
)

REMOVAL_BUDGET_SECONDS = 2


def test_temporary_workspace_handoff_is_reclaimed_by_the_verified_owner(
	tmp_path: Path,
) -> None:
	transferred: list[tuple[Path, Path]] = []
	foreign = tmp_path / "temp" / "keep.txt"
	foreign.parent.mkdir()
	foreign.write_text("keep", encoding="utf-8")
	workspace: Path | None = None

	def fail_inside_workspace() -> None:
		nonlocal workspace
		with temporary_workspace(
			tmp_path,
			cleanup_owner=lambda temp_root, run_directory: transferred.append(
				(temp_root, run_directory)
			),
		) as workspace:
			(workspace / "candidate.txt").write_text("temporary", encoding="utf-8")
			raise RuntimeError("body failed")

	with pytest.raises(RuntimeError, match="body failed"):
		fail_inside_workspace()
	assert workspace is not None
	assert workspace.is_dir()
	assert len(transferred) == 1
	cleanup_handed_off_workspace(*transferred[0])
	assert not workspace.exists()
	assert foreign.read_text(encoding="utf-8") == "keep"


def test_temporary_workspace_handoff_failure_does_not_delete_locally(
	tmp_path: Path,
) -> None:
	def reject_transfer(_temp_root: Path, _run_directory: Path) -> None:
		raise RuntimeError("handoff rejected")

	with pytest.raises(TemporaryWorkspaceError) as observed:
		with temporary_workspace(tmp_path, cleanup_owner=reject_transfer):
			pass
	assert isinstance(observed.value.__cause__, RuntimeError)
	remaining = tuple((tmp_path / "temp").glob("qg-*"))
	assert len(remaining) == 1
	with temporary_workspace(tmp_path):
		pass
	assert not remaining[0].exists()


def test_temporary_workspace_root_lock_wait_uses_the_operation_deadline(
	tmp_path: Path,
) -> None:
	repository = tmp_path / "repository"
	temp_root = repository / "temp"
	temp_root.mkdir(parents=True)
	root_lock = temp_root / temp_workspace._ROOT_LOCK_NAME
	ready = tmp_path / "root-lock-ready"
	script = "\n".join(
		(
			"import os, sys, time",
			"from pathlib import Path",
			"handle = Path(sys.argv[1]).open('a+b')",
			"handle.seek(0, os.SEEK_END)",
			"if handle.tell() == 0: handle.write(b'\\0'); handle.flush()",
			"handle.seek(0)",
			"import fcntl",
			"fcntl.flock(handle.fileno(), fcntl.LOCK_EX)",
			"Path(sys.argv[2]).write_text('ready', encoding='utf-8')",
			"time.sleep(30)",
		)
	)
	process = _start_workspace_script(script, dict(os.environ), str(root_lock), str(ready))
	try:
		_wait_for_workspace_marker(ready, process)
		started = time.monotonic()
		with pytest.raises(TemporaryWorkspaceError, match="deadline"):
			with temporary_workspace(repository, deadline=started + 0.25):
				pytest.fail("workspace creation must stop at the locked root deadline")
		assert time.monotonic() - started < REMOVAL_BUDGET_SECONDS
		assert not tuple(temp_root.glob("qg-*"))
	finally:
		process.terminate()
		process.communicate(timeout=10)


def test_temporary_workspace_process_lock_wait_uses_the_operation_deadline(
	tmp_path: Path,
) -> None:
	locked = threading.Event()
	release = threading.Event()

	def hold_process_lock() -> None:
		temp_workspace._process_lock.acquire()
		locked.set()
		try:
			release.wait(timeout=1.5)
		finally:
			temp_workspace._process_lock.release()

	locker = threading.Thread(target=hold_process_lock)
	locker.start()
	try:
		assert locked.wait(timeout=2)
		started = time.monotonic()
		with pytest.raises((TemporaryWorkspaceError, TimeoutError), match="deadline"):
			with temporary_workspace(tmp_path, deadline=started + 0.2):
				pytest.fail("workspace preparation must stop at the process-lock deadline")
		elapsed = time.monotonic() - started
	finally:
		release.set()
		locker.join(timeout=2)

	assert not locker.is_alive()
	assert elapsed < 1


def test_gate_workspace_preparation_reaps_locked_root_probe_at_deadline(
	tmp_path: Path,
) -> None:
	repository = tmp_path / "repository"
	temp_root = repository / "temp"
	temp_root.mkdir(parents=True)
	root_lock = temp_root / temp_workspace._ROOT_LOCK_NAME
	ready = tmp_path / "gate-root-lock-ready"
	script = "\n".join(
		(
			"import os, sys, time",
			"from pathlib import Path",
			"handle = Path(sys.argv[1]).open('a+b')",
			"handle.seek(0, os.SEEK_END)",
			"if handle.tell() == 0: handle.write(b'\\0'); handle.flush()",
			"handle.seek(0)",
			"import fcntl",
			"fcntl.flock(handle.fileno(), fcntl.LOCK_EX)",
			"Path(sys.argv[2]).write_text('ready', encoding='utf-8')",
			"time.sleep(30)",
		)
	)
	process = _start_workspace_script(script, dict(os.environ), str(root_lock), str(ready))
	gate = GateOperation(repository, "check", timeout_seconds=0.25, cleanup_seconds=1)
	started = time.monotonic()
	try:
		_wait_for_workspace_marker(ready, process)
		with gate:
			with gate.stage("temporary.workspace", "repository temporary workspace"):
				with temporary_workspace(repository, deadline=gate.deadline):
					pytest.fail("workspace preparation must stop at the operation deadline")
		verdict = gate.verdict()
		assert verdict.exit_code == EXIT_UNCHECKED
		assert verdict.operation is not None
		assert verdict.operation.timed_out
		assert verdict.operation.current_stage == "temporary.workspace"
		assert time.monotonic() - started < REMOVAL_BUDGET_SECONDS
		assert not tuple(temp_root.glob("qg-*"))
	finally:
		process.terminate()
		process.communicate(timeout=10)
