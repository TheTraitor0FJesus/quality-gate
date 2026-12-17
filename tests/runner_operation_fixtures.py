"""Shared fixtures for operation-aware runner tests."""

from contextlib import nullcontext

import pytest

from quality_gate.environments import admission


@pytest.fixture(autouse=True)
def isolate_runner_unit_tests_from_host_gate_slots(monkeypatch: pytest.MonkeyPatch) -> None:
	# Admission behavior is tested explicitly below and in test_native_gate_queue.py.
	monkeypatch.setattr(admission, "gate_admission", lambda: nullcontext())
