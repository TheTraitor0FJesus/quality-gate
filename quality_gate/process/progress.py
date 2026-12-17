"""Bounded live observations, independent of final reporting and verdicts."""

from __future__ import annotations

import sys
import time
from collections.abc import Iterable
from threading import Event, Thread

from ..core.contracts import MAX_TELEMETRY_TEXT, CheckResult, Status, redact

_INTERVAL = 30
_PHASES = frozenset(
	{
		"candidate.snapshot",
		"policy.cache-validation",
		"candidate.snapshot-validation",
		"cleanup",
	}
)


def report(message: str, secrets: tuple[str, ...] = ()) -> None:
	text = redact(message, secrets).replace("\n", " ").replace("\r", " ")
	try:
		sys.stderr.write(f"QUALITY GATE: {text[:MAX_TELEMETRY_TEXT]}\n")
		sys.stderr.flush()
	except (OSError, ValueError):
		return


class Progress:
	def __init__(self) -> None:
		self.active: tuple[str, float] | None = None
		self.last = 0.0
		self.completed: set[str] = set()
		self.planned: set[str] = set()
		self.stop = Event()
		self.timer = Thread(target=self._announce, daemon=True)

	def open(self) -> None:
		self.timer.start()

	def close(self) -> None:
		self.stop.set()
		self.timer.join()

	def __enter__(self) -> Progress:
		self.open()
		return self

	def __exit__(self, *_args: object) -> None:
		self.close()

	def _announce(self) -> None:
		while not self.stop.wait(_INTERVAL):
			self.elapsed(time.monotonic())

	def elapsed(self, now: float) -> None:
		current = self.active
		if current and now - self.last >= _INTERVAL:
			self.last = now
			report(f"{current[0]}: elapsed {int(now - current[1])}s")

	def start(self, name: str, now: float) -> None:
		self.last = now
		self.active = name, now
		report(f"start {name}")

	def plan(self, checks: Iterable[str]) -> None:
		new = [name for name in checks if name not in self.planned]
		if new:
			self.planned.update(new)
			line = "plan: " + new[0]
			for name in new[1:]:
				if len(line) + len(name) + 2 > MAX_TELEMETRY_TEXT:
					report(line)
					line = "plan: " + name
				else:
					line += ", " + name
			report(line)

	def begin(self, name: str, *, check: bool, started: float) -> None:
		if check or name in _PHASES:
			self.start(name, started)

	def finish(self, name: str, *, completed: bool) -> None:
		if self.active and self.active[0] == name:
			self.active = None
			if not completed:
				report(f"{name}: incomplete; see final diagnostics")
			elif name in _PHASES or name == "manifest.contract":
				report(f"{name}: completed")

	def result(self, result: CheckResult) -> None:
		name = result.check_id
		if name in self.completed:
			return
		self.completed.add(name)
		timing = result.telemetry
		status = result.status.value
		detail = ""
		if timing and timing.disposition == "reused":
			detail = f"; reused: {timing.reason}"
		elif timing and timing.disposition == "not-run" and result.status == Status.UNCHECKED:
			status = "not-run"
		if result.status != Status.PASSED:
			detail += f"; {result.summary}"
			if result.recovery_action and result.status in {Status.FAILED, Status.UNCHECKED}:
				detail += f"; {result.recovery_action}"
		report(f"{name}: {status}{detail}", result._secrets)
