"""Supervise bounded publisher subprocess trees."""

from __future__ import annotations

import os
import signal
import subprocess
from threading import Lock


def _kill_process_group(process_id: int) -> None:
	try:
		os.killpg(process_id, signal.SIGKILL)
	except ProcessLookupError:
		pass


class _CommandControl:
	"""Serialize process-group termination and final cleanup."""

	def __init__(self, process: subprocess.Popen[bytes]) -> None:
		self.process = process
		self._closed = False
		self._lock = Lock()

	def terminate(self) -> None:
		with self._lock:
			if not self._closed:
				_kill_process_group(self.process.pid)

	def close(self) -> None:
		with self._lock:
			if not self._closed:
				_kill_process_group(self.process.pid)
				self._closed = True


class _CommandSession:
	def __init__(self, process: subprocess.Popen[bytes], control: _CommandControl) -> None:
		self.process = process
		self.control = control


class _CommandOutput:
	"""Collect bounded child output and wake the process supervisor on failure."""

	def __init__(self) -> None:
		self.stdout = bytearray()
		self.stderr = bytearray()
		self.failures: list[str] = []
		self._lock = Lock()

	def fail(self, detail: str, control: _CommandControl) -> None:
		with self._lock:
			self.failures.append(detail)
		try:
			control.terminate()
		# Record platform-specific containment failures without crashing the monitor.
		except Exception:  # noqa: BLE001
			with self._lock:
				self.failures.append("command process containment failed")

	def failure(self) -> str | None:
		with self._lock:
			return self.failures[0] if self.failures else None

	def failures_snapshot(self) -> tuple[str, ...]:
		with self._lock:
			return tuple(self.failures)


def _spawn_bounded_command(command: list[str], environment: dict[str, str]) -> _CommandSession:
	process = subprocess.Popen(
		command,
		stdin=subprocess.DEVNULL,
		stdout=subprocess.PIPE,
		stderr=subprocess.PIPE,
		env=environment,
		start_new_session=True,
	)
	return _CommandSession(process, _CommandControl(process))
