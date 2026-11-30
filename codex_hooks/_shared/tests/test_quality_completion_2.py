from __future__ import annotations

from .quality_completion_fixture import (
	Path,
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
	shell_snapshot_unrecorded,
	sqlite3,
	tempfile,
	unittest,
)


class ShellCompletion2(_ShellCompletionBase):
	def test_unrecorded_call_in_terminal_turn_is_retained_without_pinning_fresh_edits(self) -> None:
		path = self.history(turn_status="completed")
		state = self.base / "state"
		self.assertEqual(attribute(self.payload, state_dir=state)["status"], "pending")
		group = state / hashlib.sha256(str(self.root).encode()).hexdigest()
		owned = group / (shell_event_key(self.payload) + ".json")
		snapshot = json.loads(owned.read_bytes())
		with closing(sqlite3.connect(path)) as database, database:
			database.execute("DELETE FROM thread_items")
		(self.root / "earlier.py").write_bytes(b"VALUE = 0\n")
		(group / ".conflict").touch()
		retry = {**self.payload, "turn_id": "next-turn", "tool_use_id": "next-call"}
		with patch(
			"_shared.quality_coordinator.load_settings",
			return_value={
				"current": {
					"enabled": ["integrity"],
					"budget_seconds": 10.0,
				}
			},
		):
			feedback = coordinate(retry, settings_path=self.host / "settings.json", state_dir=state)
		self.assertIn("earlier edits remain unchecked", json.dumps(feedback))
		self.assertNotIn('"decision": "block"', json.dumps(feedback))
		self.assertFalse(owned.exists())
		self.assertFalse((group / ".conflict").exists())
		archive = state / "unconfirmed" / group.name / owned.name
		self.assertEqual(
			json.loads(archive.read_bytes()),
			{"reason": "abandoned_shell_call", "snapshot": snapshot},
		)
		(self.root / "a.py").write_bytes(b"VALUE = 1\n")
		result = attribute(
			{**retry, "hook_event_name": "PostToolUse", "tool_response": {"exit_code": 0}},
			state_dir=state,
		)
		self.assertEqual(result["status"], "attributed")
		self.assertTrue(archive.exists())
		next_call = {**retry, "tool_use_id": "third-call"}
		self.assertEqual(attribute(next_call, state_dir=state)["warnings"], [])

	def test_unrecorded_call_without_observed_changes_does_not_warn(self) -> None:
		path = self.history(turn_status="completed")
		state = self.base / "state"
		self.assertEqual(attribute(self.payload, state_dir=state)["status"], "pending")
		with closing(sqlite3.connect(path)) as database, database:
			database.execute("DELETE FROM thread_items")
		retry = {**self.payload, "turn_id": "next-turn", "tool_use_id": "next-call"}
		result = attribute(retry, state_dir=state)
		self.assertEqual(result["warnings"], [])
		self.assertEqual(len(list((state / "unconfirmed").rglob("*.json"))), 1)
		(self.root / "new.py").write_bytes(b"VALUE = 1\n")
		completed = attribute(
			{**retry, "hook_event_name": "PostToolUse", "tool_response": {"exit_code": 0}},
			state_dir=state,
		)
		self.assertEqual([item["path"] for item in completed["files"]], ["new.py"])

	def test_unrecorded_call_requires_terminal_turn_and_exact_snapshot_identity(self) -> None:
		state = self.base / "state"
		self.assertEqual(attribute(self.payload, state_dir=state)["status"], "pending")
		group = state / hashlib.sha256(str(self.root).encode()).hexdigest()
		key = shell_event_key(self.payload)
		snapshot = json.loads((group / (key + ".json")).read_bytes())
		for turn_status in ("in_progress", "unknown", "completed"):
			with self.subTest(turn_status=turn_status):
				path = self.history(turn_status=turn_status)
				self.assertFalse(shell_snapshot_unrecorded(snapshot, key))
				with closing(sqlite3.connect(path)) as database, database:
					database.execute("DELETE FROM thread_items")
				self.assertEqual(
					shell_snapshot_unrecorded(snapshot, key), turn_status == "completed"
				)
		self.assertFalse(shell_snapshot_unrecorded(snapshot, "other-key"))
		self.assertFalse(shell_snapshot_unrecorded({**snapshot, "turn_id": "missing"}, key))
		self.assertFalse(shell_snapshot_unrecorded(snapshot, key, deadline=0.0))
		path.unlink()
		self.assertFalse(shell_snapshot_unrecorded(snapshot, key))
		self.assertFalse(path.exists())

	def test_finished_command_in_active_turn_is_not_reclaimed_by_new_pre(self) -> None:
		self.history(turn_status="in_progress")
		state = self.base / "state"
		self.assertEqual(attribute(self.payload, state_dir=state)["status"], "pending")
		retry = {**self.payload, "tool_use_id": "another-call"}
		self.assertEqual(attribute(retry, state_dir=state)["status"], "pending")
		self.assertEqual(len(list(state.glob("*/*.json"))), 2)

	def test_trusted_completed_call_confirms_changed_content(self) -> None:
		result = self.invoke([self.record()])
		self.assertEqual(result["status"], "attributed", result)
		self.assertEqual(result["files"][0]["path"], "a.py")
		self.assertNotIn("source must not", json.dumps(result))

	@unittest.skipUnless(os.name == "nt", "Windows extended path notation")
	def test_windows_extended_transcript_path_preserves_host_ownership(self) -> None:
		self.payload["transcript_path"] = "\\\\?\\" + str(self.transcript)
		result = self.invoke([self.record()])
		self.assertEqual(result["status"], "attributed", result)

	def test_actual_failure_cannot_be_overridden_by_success_in_stdout(self) -> None:
		self.payload["tool_response"] = "Exit code: 0\nWall time: 0 seconds\nOutput:\n"
		result = self.invoke([self.record(7)])
		self.assertEqual(result["status"], "unchecked", result)
		self.assertEqual(result["reason"], "mutation_failed")
		self.assertEqual(result["files"][0]["path"], "a.py")

	def test_nested_cwd_inside_the_observed_project_preserves_coverage(self) -> None:
		result = self.nested_cwd_result()
		self.assertEqual(result["status"], "attributed", result)
		self.assertEqual(result["files"][0]["root"], str(self.root.resolve()))

	def test_nested_cwd_inside_an_unmanaged_tree_preserves_coverage(self) -> None:
		# Gate places its default temp inside Git; this case needs a genuinely unmarked tree.
		storage = Path(os.environ.get("PYTHON_HOOK_TEST_STORAGE", str(Path.home())))
		if any(
			(parent / marker).exists()
			for parent in (storage, *storage.parents)
			for marker in (".git", "quality-gate.toml")
		):
			self.skipTest(
				"Isolated profile has an enclosing project; genuine unmanaged storage unavailable"
			)
		with tempfile.TemporaryDirectory(prefix="codex-hook-unmanaged-", dir=storage) as directory:
			self.base = Path(directory)
			self.root = self.base / "project"
			self.root.mkdir()
			self.payload["cwd"] = str(self.root)
			result = self.nested_cwd_result()
			self.assertEqual(result["status"], "attributed", result)
			self.assertEqual(result["files"][0]["root"], str(self.root.resolve()))

	def test_nested_project_or_changed_explicit_workdir_remains_unchecked(self) -> None:
		nested = self.root / "nested"
		nested.mkdir()
		(nested / ".git").mkdir()
		record = self.record()
		record["payload"]["item"]["cwd"] = nested.as_uri()
		result = self.invoke([record])
		self.assertEqual(result["status"], "unchecked", result)
		self.assertEqual(result["reason"], "mutation_not_confirmed")
		self.payload["tool_input"]["workdir"] = str(nested)
		result = self.invoke([self.record()])
		self.assertEqual(result["status"], "unchecked", result)
		self.assertEqual(result["reason"], "mutation_not_confirmed")

	def test_mismatched_or_incomplete_records_cannot_confirm_a_call(self) -> None:
		for field, value in (
			("thread_id", "other-session"),
			("turn_id", "other-turn"),
			("id", "other-call"),
			("cwd", self.base.as_uri()),
			("exit_code", True),
			("exit_code", None),
			("status", "inProgress"),
			("status", "failed"),
			("type", "OtherTool"),
		):
			with self.subTest(field=field, value=value):
				record = self.record()
				target = (
					record["payload"]
					if field in {"thread_id", "turn_id"}
					else record["payload"]["item"]
				)
				target[field] = value
				result = self.invoke([record])
				self.assertEqual(result["status"], "unchecked", result)
				self.assertEqual(result["reason"], "mutation_not_confirmed")

	def test_missing_or_duplicate_completion_stays_unchecked(self) -> None:
		for records in ([], [self.record(), self.record()]):
			with self.subTest(count=len(records)):
				result = self.invoke(records)
				self.assertEqual(result["status"], "unchecked", result)
				self.assertEqual(result["reason"], "mutation_not_confirmed")

	def test_project_owned_transcript_cannot_claim_success(self) -> None:
		self.transcript = self.root / f"rollout-test-{self.session}.jsonl"
		self.payload["transcript_path"] = str(self.transcript)
		result = self.invoke([self.record()])
		self.assertEqual(result["status"], "unchecked", result)
		self.assertEqual(result["reason"], "mutation_not_confirmed")

	def test_transcript_filename_must_identify_the_current_session(self) -> None:
		self.transcript = self.sessions / "rollout-test-other-session.jsonl"
		self.payload["transcript_path"] = str(self.transcript)
		result = self.invoke([self.record()])
		self.assertEqual(result["status"], "unchecked", result)

	def test_transcript_tail_is_bounded_and_does_not_reuse_an_old_record(self) -> None:
		current = (json.dumps(self.record()) + "\n").encode("utf-8")
		padding = b"x" * (2 * 1024 * 1024) + b"\n"
		self.transcript.write_bytes(current + padding)
		self.assertIsNone(shell_exit_code(self.payload))
		self.transcript.write_bytes(padding + current)
		self.assertEqual(shell_exit_code(self.payload), 0)

	def test_expired_deadline_and_malformed_or_unavailable_storage_stay_unchecked(self) -> None:
		self.transcript.write_text(json.dumps(self.record()) + "\n", encoding="utf-8")
		self.assertIsNone(shell_exit_code(self.payload, deadline=0.0))
		self.transcript.write_bytes(b"not JSON\n{\n")
		self.assertIsNone(shell_exit_code(self.payload))
		self.transcript.unlink()
		self.assertIsNone(shell_exit_code(self.payload))

	def test_linked_transcript_cannot_supply_completion_metadata(self) -> None:
		external = self.base / "external.jsonl"
		external.write_text(json.dumps(self.record()) + "\n", encoding="utf-8")
		try:
			self.transcript.symlink_to(external)
		except OSError:
			self.skipTest("OS account cannot create symbolic links")
		self.assertIsNone(shell_exit_code(self.payload))
