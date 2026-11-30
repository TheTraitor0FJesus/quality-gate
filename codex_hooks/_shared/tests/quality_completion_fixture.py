"""Shell attribution uses trusted completion metadata rather than program output."""

from __future__ import annotations

import hashlib as hashlib
import json as json
import os as os
import sqlite3 as sqlite3
import sys as sys
import tempfile as tempfile
import unittest as unittest
from contextlib import closing as closing
from pathlib import Path as Path
from unittest.mock import patch as patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from _shared.quality_completion import (
	shell_exit_code as shell_exit_code,
)
from _shared.quality_completion import (
	shell_snapshot_finished as shell_snapshot_finished,
)
from _shared.quality_completion import (
	shell_snapshot_unrecorded as shell_snapshot_unrecorded,
)
from _shared.quality_coordinator import coordinate as coordinate
from _shared.quality_events import attribute as attribute
from _shared.quality_events import shell_event_key as shell_event_key


class _ShellCompletionBase(unittest.TestCase):
	def setUp(self) -> None:
		directory = tempfile.TemporaryDirectory()
		self.addCleanup(directory.cleanup)
		self.base = Path(directory.name).resolve()
		self.root = self.base / "project"
		self.root.mkdir()
		(self.root / ".git").mkdir()
		self.host = self.base / "host"
		self.sessions = self.host / "sessions"
		self.sessions.mkdir(parents=True)
		self.session = "11111111-1111-1111-1111-111111111111"
		self.turn = "22222222-2222-2222-2222-222222222222"
		self.transcript = self.sessions / f"rollout-test-{self.session}.jsonl"
		self.payload: dict = {
			"session_id": self.session,
			"turn_id": self.turn,
			"tool_use_id": "exec-test-call",
			"hook_event_name": "PreToolUse",
			"tool_name": "Bash",
			"cwd": str(self.root),
			"transcript_path": str(self.transcript),
			"tool_input": {"command": "opaque"},
			"tool_response": "untrusted output",
		}
		environment = patch.dict(os.environ, {"CODEX_HOME": str(self.host)})
		environment.start()
		self.addCleanup(environment.stop)

	def record(self, code: object = 0) -> dict:
		return {
			"type": "event_msg",
			"payload": {
				"type": "item_completed",
				"thread_id": self.session,
				"turn_id": self.turn,
				"item": {
					"type": "CommandExecution",
					"id": "exec-test-call",
					"cwd": self.root.as_uri(),
					"exit_code": code,
					"status": "completed" if code == 0 else "failed",
					"aggregated_output": "source must not enter the attribution result",
				},
			},
		}

	def history(
		self,
		*,
		code: object = 0,
		status: str = "completed",
		turn_status: str = "completed",
		**overrides: object,
	) -> Path:
		path = self.host / "thread_history_1.sqlite"
		item: dict[str, object] = {
			"type": "commandExecution",
			"id": self.payload["tool_use_id"],
			"status": status,
			"exitCode": code,
			"cwd": str(self.root),
		}
		item.update(overrides)
		with closing(sqlite3.connect(path)) as database, database:
			database.execute(
				"CREATE TABLE IF NOT EXISTS thread_items (thread_id TEXT, turn_id TEXT, "
				"item_id TEXT, item_json TEXT, item_type TEXT, rollout_ordinal INTEGER)"
			)
			database.execute(
				"CREATE TABLE IF NOT EXISTS thread_turns "
				"(thread_id TEXT, turn_id TEXT, status TEXT)"
			)
			database.execute("DELETE FROM thread_items")
			database.execute("DELETE FROM thread_turns")
			database.execute(
				"INSERT INTO thread_items VALUES (?, ?, ?, ?, 'commandExecution', 1)",
				(self.session, self.turn, self.payload["tool_use_id"], json.dumps(item)),
			)
			database.execute(
				"INSERT INTO thread_turns VALUES (?, ?, ?)",
				(self.session, self.turn, turn_status),
			)
		return path

	def child_history(self, *, kind: str = "started", parent: str | None = None) -> Path:
		path = self.history()
		child = "33333333-3333-3333-3333-333333333333"
		spawn = {"type": "subAgentActivity", "kind": kind, "agentThreadId": child}
		with closing(sqlite3.connect(path)) as database, database:
			database.execute("UPDATE thread_items SET thread_id=?", (child,))
			database.execute("UPDATE thread_turns SET thread_id=?", (child,))
			database.execute(
				"INSERT INTO thread_items VALUES (?, ?, ?, ?, 'subAgentActivity', 2)",
				(parent or self.session, "parent-turn", "spawn", json.dumps(spawn)),
			)
		return path

	def invoke(self, records: list[dict]) -> dict:
		self.transcript.write_text(
			"".join(json.dumps(record) + "\n" for record in records), encoding="utf-8"
		)
		self.payload["hook_event_name"] = "PreToolUse"
		before = attribute(self.payload, state_dir=self.base / "state")
		self.assertEqual(before["status"], "pending", before)
		(self.root / "a.py").write_text("VALUE = 1\n", encoding="utf-8")
		self.payload["hook_event_name"] = "PostToolUse"
		return attribute(self.payload, state_dir=self.base / "state")

	def nested_cwd_result(self) -> dict:
		nested = self.root / "nested"
		nested.mkdir()
		record = self.record()
		record["payload"]["item"]["cwd"] = nested.as_uri()
		return self.invoke([record])
