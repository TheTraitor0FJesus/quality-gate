from __future__ import annotations

from .quality_completion_fixture import (
	_ShellCompletionBase,
	attribute,
	closing,
	coordinate,
	hashlib,
	json,
	os,
	patch,
	shell_event_key,
	shell_exit_code,
	shell_snapshot_finished,
	shell_snapshot_unrecorded,
	sqlite3,
	unittest,
)


class ShellCompletion(_ShellCompletionBase):
	def test_native_child_shell_uses_parent_session_and_host_proven_child_identity(self) -> None:
		self.child_history()
		state = self.base / "state"
		self.assertEqual(attribute(self.payload, state_dir=state)["status"], "pending")
		(self.root / "a.py").write_bytes(b"VALUE = 1\n")
		result = attribute({**self.payload, "hook_event_name": "PostToolUse"}, state_dir=state)
		self.assertEqual(result["status"], "attributed")
		self.assertEqual([item["path"] for item in result["files"]], ["a.py"])
		self.assertTrue(
			shell_snapshot_finished(
				{**self.payload, "root": str(self.root)},
				shell_event_key(self.payload),
				terminal_turn=True,
			)
		)

	def test_foreign_or_unproven_child_cannot_supply_completion(self) -> None:
		for kind, parent in (("completed", self.session), ("started", "foreign-parent")):
			with self.subTest(kind=kind, parent=parent):
				self.child_history(kind=kind, parent=parent)
				self.assertIsNone(shell_exit_code(self.payload))

	def test_effective_event_cwd_covers_external_project_without_workdir_field(self) -> None:
		external = self.base / "external-project"
		external.mkdir()
		(external / ".git").mkdir()
		untouched = self.root / "untouched.py"
		untouched.write_bytes(b"VALUE = 1\n")
		payload = {**self.payload, "cwd": str(external)}
		self.assertNotIn("workdir", payload["tool_input"])
		state = self.base / "state"
		for value in (1, 2):
			with self.subTest(value=value):
				payload["tool_use_id"] = f"exec-external-{value}"
				self.payload["tool_use_id"] = payload["tool_use_id"]
				self.assertEqual(attribute(payload, state_dir=state)["status"], "pending")
				content = f"VALUE = {value}\n".encode()
				(external / "a.py").write_bytes(content)
				self.history(cwd=str(external))
				result = attribute({**payload, "hook_event_name": "PostToolUse"}, state_dir=state)
				self.assertEqual(result["status"], "attributed", result)
				self.assertEqual(len(result["files"]), 1)
				self.assertEqual(result["files"][0]["root"], str(external))
				self.assertEqual(result["files"][0]["path"], "a.py")
				self.assertEqual(result["files"][0]["sha256"], hashlib.sha256(content).hexdigest())
				self.assertTrue(result["write_allowed"])
		self.assertEqual(untouched.read_bytes(), b"VALUE = 1\n")

	def test_native_child_terminal_missing_call_is_retained_as_unconfirmed(self) -> None:
		path = self.child_history()
		with closing(sqlite3.connect(path)) as database, database:
			database.execute("DELETE FROM thread_items WHERE item_type='commandExecution'")
		self.assertTrue(shell_snapshot_unrecorded(self.payload, shell_event_key(self.payload)))
		with closing(sqlite3.connect(path)) as database, database:
			database.execute("UPDATE thread_turns SET status='in_progress'")
		self.assertFalse(shell_snapshot_unrecorded(self.payload, shell_event_key(self.payload)))

	def test_native_child_cycles_are_bounded_and_do_not_replace_exact_call_matching(self) -> None:
		path = self.child_history()
		with closing(sqlite3.connect(path)) as database, database:
			cycle = {"type": "subAgentActivity", "kind": "started", "agentThreadId": self.session}
			database.execute(
				"INSERT INTO thread_items VALUES (?, ?, ?, ?, 'subAgentActivity', 3)",
				("33333333-3333-3333-3333-333333333333", self.turn, "cycle", json.dumps(cycle)),
			)
		self.assertEqual(shell_exit_code(self.payload), 0)
		self.assertIsNone(shell_exit_code({**self.payload, "tool_use_id": "other"}))

	def test_host_history_accepts_completed_and_failed_commands_without_writes(self) -> None:
		for code in (0, 1):
			with self.subTest(code=code):
				path = self.history(code=code, status="completed" if code == 0 else "failed")
				before = path.read_bytes()
				self.assertEqual(shell_exit_code(self.payload), code)
				self.assertEqual(path.read_bytes(), before)
				self.assertFalse(path.with_name(path.name + "-journal").exists())

	def test_host_history_rejects_other_calls_turns_sessions_and_directories(self) -> None:
		self.history()
		for changed in (
			{"session_id": "other"},
			{"turn_id": "other"},
			{"tool_use_id": "other"},
			{"tool_input": {"workdir": str(self.root / "elsewhere")}},
		):
			with self.subTest(changed=changed):
				self.assertIsNone(shell_exit_code({**self.payload, **changed}))

	def test_host_history_rejects_nonterminal_or_invalid_completion(self) -> None:
		for status, code, changed in (
			("inProgress", None, {}),
			("inProgress", 0, {}),
			("completed", True, {}),
			("completed", "0", {}),
			("completed", None, {}),
			("completed", 0, {"type": "other"}),
			("completed", 0, {"id": "other"}),
			("completed", 0, {"cwd": str(self.base)}),
		):
			with self.subTest(status=status, code=code, changed=changed):
				self.history(status=status, code=code, **changed)
				self.assertIsNone(shell_exit_code(self.payload))

	def test_host_history_missing_corrupt_unknown_or_expired_stays_unchecked(self) -> None:
		path = self.host / "thread_history_1.sqlite"
		self.assertIsNone(shell_exit_code(self.payload))
		self.assertFalse(path.exists())
		path.write_bytes(b"not a database")
		self.assertIsNone(shell_exit_code(self.payload))
		path.unlink()
		with closing(sqlite3.connect(path)) as database, database:
			database.execute("CREATE TABLE unknown (value TEXT)")
		self.assertIsNone(shell_exit_code(self.payload))
		self.history()
		self.assertIsNone(shell_exit_code(self.payload, deadline=0.0))

	def test_project_owned_history_cannot_confirm_completion(self) -> None:
		self.host = self.root / "host"
		self.host.mkdir()
		self.history()
		with patch.dict(os.environ, {"CODEX_HOME": str(self.host)}):
			self.assertIsNone(shell_exit_code(self.payload))

	def test_hardlinked_host_history_cannot_confirm_completion(self) -> None:
		path = self.history()
		alias = self.base / "history-alias.sqlite"
		alias.hardlink_to(path)
		self.assertIsNone(shell_exit_code(self.payload))

	@unittest.skipUnless(os.name == "nt", "Windows short-path ownership regression")
	def test_project_owned_history_short_alias_cannot_confirm_completion(self) -> None:
		import ctypes
		from ctypes import wintypes

		self.host = self.root / "project-owned-host-history"
		self.host.mkdir()
		self.history()
		get_short = ctypes.windll.kernel32.GetShortPathNameW
		get_short.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
		get_short.restype = wintypes.DWORD
		buffer = ctypes.create_unicode_buffer(32768)
		self.assertGreater(get_short(str(self.host), buffer, len(buffer)), 0)
		if buffer.value.casefold() == str(self.host).casefold():
			self.skipTest("Volume does not generate short aliases")
		with patch.dict(os.environ, {"CODEX_HOME": buffer.value}):
			self.assertIsNone(shell_exit_code(self.payload))

	def test_next_pre_recovers_legacy_capture_only_after_command_and_turn_finish(self) -> None:
		self.history(code=1, status="failed")
		state = self.base / "state"
		group = state / hashlib.sha256(str(self.root).encode()).hexdigest()
		group.mkdir(parents=True)
		owned = group / (shell_event_key(self.payload) + ".json")
		owned.write_text(
			json.dumps({"root": str(self.root), "session_id": self.session, "before": {}}),
			encoding="utf-8",
		)
		(group / ".conflict").touch()
		retry = {**self.payload, "turn_id": "next-turn", "tool_use_id": "next-call"}
		self.assertEqual(attribute(retry, state_dir=state)["status"], "pending")
		self.assertFalse(owned.exists())
		self.assertFalse((group / ".conflict").exists())
		(self.root / "a.py").write_bytes(b"VALUE = 1\n")
		result = attribute(
			{**retry, "hook_event_name": "PostToolUse", "tool_response": {"exit_code": 0}},
			state_dir=state,
		)
		self.assertEqual(result["status"], "attributed")

	def test_terminal_events_preserve_running_commands(self) -> None:
		self.history(status="inProgress", code=None)
		state = self.base / "state"
		self.assertEqual(attribute(self.payload, state_dir=state)["status"], "pending")
		for event in ("Stop", "Interrupt"):
			with self.subTest(event=event):
				coordinate(
					{**self.payload, "hook_event_name": event},
					settings_path=self.host / "settings.json",
					state_dir=state,
				)
				retry = {**self.payload, "tool_use_id": f"another-call-{event}"}
				self.assertEqual(attribute(retry, state_dir=state)["status"], "pending")

	def test_failed_launch_in_other_cwd_does_not_pin_the_project(self) -> None:
		self.history(status="inProgress", code=None, turn_status="in_progress")
		state = self.base / "state"
		self.assertEqual(attribute(self.payload, state_dir=state)["status"], "pending")
		retry = {**self.payload, "turn_id": "next-turn", "tool_use_id": "next-call"}
		self.assertFalse(
			shell_snapshot_finished(
				{"root": str(self.root), "session_id": self.session, "turn_id": self.turn},
				shell_event_key(self.payload),
				terminal_turn=True,
			)
		)
		self.history(code=-1, status="failed", cwd=str(self.base / "missing-control-directory"))
		self.assertEqual(attribute(retry, state_dir=state)["status"], "pending")
		(self.root / "a.py").write_bytes(b"VALUE = 1\n")
		result = attribute(
			{**retry, "hook_event_name": "PostToolUse", "tool_response": {"exit_code": 0}},
			state_dir=state,
		)
		self.assertEqual(result["status"], "attributed")

	def test_retiring_another_cwd_never_grants_mutation_coverage(self) -> None:
		self.history(cwd=str(self.base / "other-project"))
		state = self.base / "state"
		self.assertEqual(attribute(self.payload, state_dir=state)["status"], "pending")
		(self.root / "a.py").write_bytes(b"VALUE = 1\n")
		result = attribute({**self.payload, "hook_event_name": "PostToolUse"}, state_dir=state)
		self.assertEqual(
			(result["status"], result["reason"]), ("unchecked", "mutation_not_confirmed")
		)
		retry = {**self.payload, "tool_use_id": "next-call"}
		self.assertEqual(attribute(retry, state_dir=state)["status"], "pending")

	def test_failed_launch_recovers_in_the_same_active_turn(self) -> None:
		self.history(status="inProgress", code=None, turn_status="in_progress")
		state = self.base / "state"
		self.assertEqual(attribute(self.payload, state_dir=state)["status"], "pending")
		retry = {**self.payload, "tool_use_id": "next-call"}
		self.assertFalse(
			shell_snapshot_finished(
				{"root": str(self.root), "session_id": self.session, "turn_id": self.turn},
				shell_event_key(self.payload),
				terminal_turn=True,
			)
		)
		self.history(
			code=-1,
			status="failed",
			turn_status="in_progress",
			processId=None,
			cwd=str(self.base / "missing-directory"),
		)
		self.assertEqual(attribute(retry, state_dir=state)["status"], "pending")
		(self.root / "a.py").write_bytes(b"VALUE = 1\n")
		result = attribute(
			{**retry, "hook_event_name": "PostToolUse", "tool_response": {"exit_code": 0}},
			state_dir=state,
		)
		self.assertEqual(result["status"], "attributed")
		self.assertEqual(list(state.rglob("*.json")), [])
		self.assertEqual(list(state.rglob(".conflict")), [])

	def test_active_turn_recovery_requires_explicit_failed_launch_without_session(self) -> None:
		cases: list[tuple[int, dict[str, object]]] = [
			(-1, {}),
			(-1, {"processId": "29542"}),
			(-1, {"processId": ""}),
			(-1, {"processId": False}),
			(-1, {"processId": 0}),
			(0, {"processId": None}),
		]
		for index, (code, overrides) in enumerate(cases):
			with self.subTest(code=code, overrides=overrides):
				self.history(
					code=code,
					status="completed" if code == 0 else "failed",
					turn_status="in_progress",
					**overrides,
				)
				state = self.base / f"state-{index}"
				self.assertEqual(attribute(self.payload, state_dir=state)["status"], "pending")
				retry = {**self.payload, "tool_use_id": "next-call"}
				self.assertEqual(attribute(retry, state_dir=state)["status"], "pending")

	def test_terminal_events_clear_confirmed_commands_and_allow_retry(self) -> None:
		self.history(turn_status="in_progress")
		for event in ("Stop", "Interrupt"):
			with self.subTest(event=event):
				state = self.base / event
				self.assertEqual(attribute(self.payload, state_dir=state)["status"], "pending")
				coordinate(
					{**self.payload, "hook_event_name": event},
					settings_path=self.host / "settings.json",
					state_dir=state,
				)
				retry = {**self.payload, "tool_use_id": "next-call"}
				self.assertEqual(attribute(retry, state_dir=state)["status"], "pending")
