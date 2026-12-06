"""Native process ownership used by the normal and edit secret transports."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path

import pytest
from test_edit_check import process_alive

from quality_gate.edit_process import run_process
from quality_gate.edit_protocol import EditError


@pytest.mark.skipif(sys.platform != "linux", reason="Linux process-state semantics")
def test_process_alive_distinguishes_live_and_zombie_processes() -> None:
	live = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
	finished = subprocess.Popen([sys.executable, "-c", "pass"])
	try:
		assert process_alive(live.pid)
		stat = Path(f"/proc/{finished.pid}/stat")
		deadline = time.monotonic() + 3
		while time.monotonic() < deadline:
			if stat.exists() and stat.read_text().rpartition(") ")[2].split()[0] == "Z":
				break
			time.sleep(0.01)
		else:
			pytest.fail("finished child did not enter zombie state")
		assert not process_alive(finished.pid)
	finally:
		live.kill()
		live.wait(timeout=3)
		finished.wait(timeout=3)


@pytest.mark.skipif(sys.platform != "linux", reason="Linux process-state semantics")
def test_process_exiting_between_existence_and_state_probes_is_dead(
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	def disappeared(_path: Path, *args: object, **kwargs: object) -> str:
		raise FileNotFoundError

	# Model exit after kill(pid, 0), before the kernel process-state file is read.
	with monkeypatch.context() as context:
		context.setattr(os, "kill", lambda *_args: None)
		context.setattr(Path, "read_text", disappeared)
		alive = process_alive(12345)
	assert not alive


@pytest.mark.parametrize("lifecycle", ["timeout", "cancelled", "orphan"])
def test_native_tree_is_owned_before_descendants_start(tmp_path: Path, lifecycle: str) -> None:
	base_python = Path(sys.base_prefix) / "python.exe" if os.name == "nt" else Path(sys.executable)
	marker = tmp_path / "child.pid"
	body = (
		"import subprocess,sys,time; from pathlib import Path; "
		"child=subprocess.Popen([sys.executable,'-I','-S','-B','-c',"
		"'import time; time.sleep(30)'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL); "
		f"marker=Path({str(marker)!r}); pending=marker.with_suffix('.pending'); "
		"pending.write_text(str(child.pid)); pending.replace(marker); "
		+ ("print('complete')" if lifecycle == "orphan" else "time.sleep(30)")
	)
	started = time.monotonic()
	try:
		if lifecycle != "orphan":
			reason = "deadline" if lifecycle == "timeout" else "cancelled"
			with pytest.raises(EditError, match=f"^{reason}$"):
				run_process(
					[str(base_python), "-I", "-S", "-B", "-c", body],
					root=tmp_path,
					environment=dict(os.environ),
					deadline=started + 2,
					own_tree=True,
					cancelled=marker.exists if lifecycle == "cancelled" else None,
				)
		else:
			code, output, diagnostics = run_process(
				[str(base_python), "-I", "-S", "-B", "-c", body],
				root=tmp_path,
				environment=dict(os.environ),
				deadline=started + 2,
				own_tree=True,
			)
			assert (code, output.strip(), diagnostics) == (0, b"complete", b"")
		assert marker.is_file(), "The owned descendant must start before cancellation."
		pid = int(marker.read_text())
		# Killing is asynchronous; allow the kernel/init to finish reaping the child.
		cleanup_deadline = time.monotonic() + 1
		while process_alive(pid) and time.monotonic() < cleanup_deadline:
			time.sleep(0.01)
		assert not process_alive(pid)
	finally:
		if marker.exists() and process_alive(int(marker.read_text())):
			with suppress(ProcessLookupError):
				os.kill(int(marker.read_text()), signal.SIGTERM)


def test_overflow_never_exposes_native_output(tmp_path: Path) -> None:
	body = (
		"import sys; sys.stdout.write('sensitive-synthetic' * 10000); sys.stderr.write('private')"
	)
	with pytest.raises(EditError, match=r"^limits$"):
		run_process(
			[sys.executable, "-I", "-S", "-B", "-c", body],
			root=tmp_path,
			environment=dict(os.environ),
			deadline=time.monotonic() + 3,
			limit=1024,
			own_tree=True,
		)
