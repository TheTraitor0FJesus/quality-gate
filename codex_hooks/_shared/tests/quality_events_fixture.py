"""Behavior tests for the executable Codex event attribution boundary."""

from __future__ import annotations

import hashlib as hashlib
import json as json
import os as os
import subprocess as subprocess
import sys as sys
import tempfile as tempfile
import unittest as unittest
from itertools import chain as chain
from itertools import repeat as repeat
from pathlib import Path as Path
from unittest.mock import patch as patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from _shared.quality_coordinator import coordinate as coordinate
from _shared.quality_events import (
	MAX_SNAPSHOT_BYTES as MAX_SNAPSHOT_BYTES,
)
from _shared.quality_events import (
	attribute as attribute,
)
from _shared.quality_events import (
	clear_session_snapshots as clear_session_snapshots,
)
from _shared.quality_events import (
	snapshot_tree as snapshot_tree,
)
from _shared.quality_settings import settings_operation as settings_operation

ENTRY = Path(__file__).resolve().parents[1] / "quality_events.py"


class _ShellDeadlineBase(unittest.TestCase):
	def setUp(self) -> None:
		directory = tempfile.TemporaryDirectory()
		self.addCleanup(directory.cleanup)
		self.base = Path(directory.name)
		self.root = self.base / "project"
		self.root.mkdir()
		(self.root / ".git").mkdir()
		(self.root / "a.py").write_bytes(b"value = 1\n")
		self.payload = {
			"hook_event_name": "PreToolUse",
			"session_id": "deadline-test",
			"tool_use_id": "deadline-01",
			"tool_name": "Bash",
			"cwd": str(self.root),
			"tool_input": {"command": "opaque"},
		}


class _SnapshotLimitsBase(unittest.TestCase):
	pass


class _PatchEventsBase(unittest.TestCase):
	def invoke(self, root: Path, command: str, response: object) -> dict:
		payload = {
			"hook_event_name": "PostToolUse",
			"session_id": "test-session",
			"tool_use_id": "test-call",
			"tool_name": "apply_patch",
			"cwd": str(root),
			"tool_input": {"command": command},
			"tool_response": response,
		}
		result = subprocess.run(
			[sys.executable, "-B", str(ENTRY)],
			input=json.dumps(payload),
			capture_output=True,
			text=True,
			encoding="utf-8",
			timeout=5,
		)
		self.assertEqual(result.returncode, 0, result.stderr)
		return json.loads(result.stdout)


class _ShellEventsBase(unittest.TestCase):
	"""Exact changes come from snapshots, not shell command guesses."""

	def invoke(
		self, root: Path, state: Path, event: str, response: object = None, call: str = "call-01"
	) -> dict:
		root.mkdir(parents=True, exist_ok=True)
		(root / ".git").mkdir(exist_ok=True)
		payload = {
			"hook_event_name": event,
			"session_id": "shell-test",
			"tool_use_id": call,
			"tool_name": "Bash",
			"cwd": str(root),
			"tool_input": {"command": "opaque command", "workdir": str(root)},
			"tool_response": response,
		}
		result = subprocess.run(
			[sys.executable, "-B", str(ENTRY), "--state-dir", str(state)],
			input=json.dumps(payload),
			capture_output=True,
			text=True,
			encoding="utf-8",
			timeout=15,
		)
		self.assertEqual(result.returncode, 0, result.stderr)
		return json.loads(result.stdout)
