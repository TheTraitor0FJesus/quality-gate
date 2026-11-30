"""Model-visible feedback without raw provider diagnostics or source fragments."""

from __future__ import annotations

import json as json
import sys as sys
import tempfile as tempfile
import unittest as unittest
from copy import deepcopy as deepcopy
from pathlib import Path as Path
from typing import Any as Any
from unittest.mock import patch as patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from _shared import quality_feedback as quality_feedback
from _shared.quality_feedback import feedback as feedback


class _ModelFeedbackBase(unittest.TestCase):
	def setUp(self) -> None:
		directory = tempfile.TemporaryDirectory()
		self.addCleanup(directory.cleanup)
		runtime = patch.object(
			quality_feedback, "runtime_directory", return_value=Path(directory.name)
		)
		runtime.start()
		self.addCleanup(runtime.stop)

	def delivery_fixture(self, base: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
		root = base / "project"
		root.mkdir()
		reports: list[dict[str, Any]] = [
			{
				"check": "ruff",
				"schema": 1,
				"status": "failed",
				"root": str(root),
				"engine_version": "2.6.1",
				"files": [
					{
						"path": "a.py",
						"sha256": "a" * 64,
						"status": "failed",
						"format": "passed",
						"findings": [
							{"check_id": "ruff", "rule": "F401", "line": 7, "column": 8},
							{"check_id": "ruff", "rule": "E501", "line": 80, "column": 89},
						],
					},
				],
				"selections": [{"policy_release": "v2.4.2", "runtime_fingerprint": "b" * 64}],
				"inputs": [{"path": "pyproject.toml", "sha256": "c" * 64}],
				"stderr": "synthetic-private-fragment",
			},
			{"check": "legacy_security", "status": "passed", "files": []},
		]
		arguments: dict[str, Any] = {
			"session_id": "delivery-test",
			"settings": {"provider_release": "v2.6.1", "enabled": ["ruff"]},
			"state_dir": base / "state",
			"evidence_dir": base / "evidence",
		}
		return reports, arguments


class _ActionableFeedbackBase(unittest.TestCase):
	pass
