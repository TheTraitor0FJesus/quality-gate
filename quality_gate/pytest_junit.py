"""Pytest entrypoint retaining a separate JUnit record for every subtest report."""

from __future__ import annotations

import sys
from collections.abc import Iterator

import pytest


class SubtestRecords:
	"""Give subtests distinct report identities while downstream hooks process them."""

	def __init__(self) -> None:
		self.sequence = 0

	@pytest.hookimpl(hookwrapper=True, tryfirst=True)
	def pytest_runtest_logreport(self, report: pytest.TestReport) -> Iterator[None]:
		original = report.nodeid
		if hasattr(report, "context"):
			self.sequence += 1
			report.nodeid = f"{original}::qg-subtest-{self.sequence}"
		try:
			yield
		finally:
			report.nodeid = original


if __name__ == "__main__":
	raise SystemExit(pytest.main(sys.argv[1:], plugins=[SubtestRecords()]))
