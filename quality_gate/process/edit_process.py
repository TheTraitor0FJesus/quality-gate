"""Bounded process IO and ownership for the edit invocation supervisor."""

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path

from ..core.edit_protocol import MAX_TOOL_BYTES, EditError


class _Streams:
	def __init__(
		self,
		process: subprocess.Popen[bytes],
		payload: bytes | None,
		limit: int,
		truncate: bool = False,
	) -> None:
		self.process = process
		self.payload = payload
		self.limit = limit
		self.truncate = truncate
		self.outputs = [bytearray(), bytearray()]
		self.failures: list[str] = []
		self.readers = [
			threading.Thread(target=self.drain, args=(index,), daemon=True) for index in range(2)
		]
		if payload is not None:
			self.readers.append(threading.Thread(target=self.send, daemon=True))

	def drain(self, index: int) -> None:
		stream = self.process.stdout if index == 0 else self.process.stderr
		if stream is None:
			self.failures.append("tool_output")
			return
		try:
			with stream:
				while chunk := stream.read(4096):
					if self.truncate:
						self.outputs[index].extend(chunk)
						if len(self.outputs[index]) > self.limit:
							prefix = self.limit // 2
							self.outputs[index][:] = (
								self.outputs[index][:prefix]
								+ self.outputs[index][-(self.limit - prefix) :]
							)
						continue
					remaining = self.limit - len(self.outputs[index])
					self.outputs[index].extend(chunk[: max(0, remaining)])
					if len(chunk) > remaining and not self.failures:
						self.failures.append("limits")
		except (OSError, ValueError):
			self.failures.append("tool_output")

	def send(self) -> None:
		if self.process.stdin is None:
			return
		try:
			with self.process.stdin:
				self.process.stdin.write(self.payload or b"")
		except (OSError, ValueError):
			self.failures.append("tool_output")

	def join(self, deadline: float) -> None:
		for reader in self.readers:
			if reader.ident is not None:
				reader.join(timeout=max(0, deadline - time.monotonic()))

	def result(self, deadline: float) -> tuple[int, bytes, bytes]:
		self.join(deadline)
		if any(reader.is_alive() for reader in self.readers):
			raise EditError("deadline")
		if self.failures:
			raise EditError(self.failures[0])
		if self.process.returncode is None:
			raise EditError("tool_output")
		return self.process.returncode, bytes(self.outputs[0]), bytes(self.outputs[1])


def _stop(
	process: subprocess.Popen[bytes],
	own_tree: bool,
	deadline: float | None = None,
) -> None:
	if own_tree:
		try:
			os.killpg(process.pid, signal.SIGKILL)
		except ProcessLookupError:
			pass
	elif process.poll() is None:
		process.kill()
	try:
		process.wait(timeout=1 if deadline is None else max(0, deadline - time.monotonic()))
	except subprocess.TimeoutExpired as error:
		raise EditError("deadline") from error


def run_process(
	command: list[str],
	*,
	pass_fds: tuple[int, ...] = (),
	root: Path,
	environment: dict[str, str],
	deadline: float,
	payload: bytes | None = None,
	limit: int = MAX_TOOL_BYTES,
	own_tree: bool = False,
	on_started: Callable[[], None] | None = None,
	cancelled: Callable[[], bool] | None = None,
	cleanup_deadline: float | Callable[[], float] | None = None,
	truncate: bool = False,
) -> tuple[int, bytes, bytes]:
	"""Drain bounded streams; the supervisor owns and reaps its whole child tree."""
	if limit <= 0:
		raise EditError("limits")
	if time.monotonic() >= deadline:
		raise EditError("deadline")
	if cancelled is not None and cancelled():
		raise EditError("cancelled")
	process = subprocess.Popen(
		command,
		pass_fds=pass_fds,
		cwd=root,
		env=environment,
		stdin=subprocess.PIPE if payload is not None else subprocess.DEVNULL,
		stdout=subprocess.PIPE,
		stderr=subprocess.PIPE,
		start_new_session=own_tree,
	)
	streams = _Streams(process, payload, limit, truncate)
	try:
		if on_started is not None:
			on_started()
		for reader in streams.readers:
			reader.start()
		_wait_process(process, deadline, cancelled)
		return streams.result(deadline)
	finally:
		if cleanup_deadline is None:
			_stop(process, own_tree)
			streams.join(time.monotonic() + 1)
		else:
			cleanup_end = cleanup_deadline() if callable(cleanup_deadline) else cleanup_deadline
			try:
				_stop(process, own_tree, cleanup_end)
			finally:
				streams.join(cleanup_end)
			if any(reader.is_alive() for reader in streams.readers):
				raise EditError("deadline")


def _wait_process(
	process: subprocess.Popen[bytes], deadline: float, cancelled: Callable[[], bool] | None
) -> None:
	while True:
		if cancelled is not None and cancelled():
			raise EditError("cancelled")
		remaining = deadline - time.monotonic()
		if remaining <= 0:
			raise EditError("deadline")
		try:
			process.wait(timeout=min(0.05, remaining) if cancelled is not None else remaining)
			return
		except subprocess.TimeoutExpired as error:
			if time.monotonic() >= deadline:
				raise EditError("deadline") from error
