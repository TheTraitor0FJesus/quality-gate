from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from ..process.operation import current_operation
from ..process.snapshot import remove_snapshot
from .admission import child_admission_environment


@contextmanager
def temporary_directory(root: Path) -> Iterator[str]:
	operation = current_operation()
	if operation is None:
		with tempfile.TemporaryDirectory(prefix="quality-gate-") as directory:
			yield directory
		return
	path = Path(tempfile.mkdtemp(prefix="quality-gate-"))
	try:
		operation.register_cleanup(path)
	except BaseException:
		remove_snapshot(path)
		raise
	yield str(path)


def _safe_environment(temporary_path: str) -> dict[str, str]:
	allowed = {
		"LANG",
		"LC_ALL",
		"PATH",
		"QUALITY_GATE_QUEUE_TIMEOUT_SECONDS",
		"QUALITY_GATE_RUFF_THREADS",
	}
	environment = {key: value for key, value in os.environ.items() if key in allowed}
	environment.update(
		{
			"HOME": temporary_path,
			"TMP": temporary_path,
			"TEMP": temporary_path,
			"PYTHONIOENCODING": "utf-8",
			"PYTHONUTF8": "1",
			"PYTHONDONTWRITEBYTECODE": "1",
			"RUFF_CACHE_DIR": temporary_path,
			"MYPY_CACHE_DIR": temporary_path,
		}
	)
	environment.update(child_admission_environment())
	return environment
