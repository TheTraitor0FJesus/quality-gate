from pathlib import Path

from quality_gate.execution import runner

MAX_RUNNER_SOURCE_BYTES = 20_000


def test_runner_stays_within_requested_size_limit() -> None:
	assert len(Path(runner.__file__).read_bytes()) <= MAX_RUNNER_SOURCE_BYTES
