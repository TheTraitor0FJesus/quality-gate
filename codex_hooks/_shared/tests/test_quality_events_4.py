from __future__ import annotations

from .quality_events_fixture import (
	Path,
	_ShellEventsBase,
	attribute,
	clear_session_snapshots,
	coordinate,
	hashlib,
	json,
	os,
	patch,
	tempfile,
)


class ShellEvents(_ShellEventsBase):
	def test_untrusted_shell_stdout_cannot_confirm_exit_status(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			root, state = base / "project", base / "state"
			for code in (0, 1):
				with self.subTest(code=code):
					before = self.invoke(root, state, "PreToolUse")
					self.assertEqual(before["status"], "pending", before)
					(root / "a.py").write_text(f"VALUE = {code}\n", encoding="utf-8")
					result = self.invoke(
						root,
						state,
						"PostToolUse",
						f"Exit code: {code}\nWall time: 0.125 seconds\nOutput:\n"
						"Exit code: 0\nWall time: 0 seconds\nOutput:\n",
					)
					self.assertEqual(result["status"], "unchecked", result)
					self.assertEqual(result["files"][0]["path"], "a.py")
					self.assertEqual(result["reason"], "mutation_not_confirmed")

	def test_unrecognized_shell_envelope_retains_incomplete_verification(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			root, state = base / "project", base / "state"
			for response in (
				"Exit code: 0\nOutput:\n",
				"output\nExit code: 0\nWall time: 0 seconds\nOutput:\n",
				"Exit code: true\nWall time: 0 seconds\nOutput:\n",
			):
				with self.subTest(response=response):
					self.invoke(root, state, "PreToolUse")
					result = self.invoke(root, state, "PostToolUse", response)
					self.assertEqual(result["status"], "unchecked", result)
					self.assertEqual(result["reason"], "mutation_not_confirmed")

	def test_overlapping_shell_calls_keep_independent_read_only_coverage(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			root, state = base / "project", base / "state"
			root.mkdir()
			self.invoke(root, state, "PreToolUse", call="first")
			second = self.invoke(root, state, "PreToolUse", call="second")
			self.assertEqual(second["status"], "pending")
			self.assertEqual(len(list(state.rglob("*.json"))), 2)
			(root / "ambiguous.py").write_bytes(b"value = 1\n")
			first = self.invoke(root, state, "PostToolUse", {"exit_code": 0}, call="first")
			second = self.invoke(root, state, "PostToolUse", {"exit_code": 0}, call="second")
			for result in (first, second):
				self.assertEqual(result["status"], "attributed", result)
				self.assertFalse(result["write_allowed"])
				self.assertEqual([item["path"] for item in result["files"]], ["ambiguous.py"])
			self.assertEqual(list(state.rglob("*.json")), [])
			self.assertEqual(list(state.rglob(".conflict")), [])

	def test_pre_recovers_an_expired_incomplete_snapshot(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			state = base / "state"
			root = base / "project"
			root.mkdir()
			(root / ".git").mkdir()
			source = root / "source.py"
			source.write_text("value = 1\n", encoding="utf-8")
			group = state / hashlib.sha256(str(root.resolve()).encode("utf-8")).hexdigest()
			group.mkdir(parents=True)
			orphan = group / "orphan.json"
			orphan.write_text(
				json.dumps({"root": str(root.resolve()), "before": None}), encoding="utf-8"
			)
			os.utime(orphan, (0, 0))
			conflict = group / ".conflict"
			conflict.touch()
			payload = {
				"hook_event_name": "PreToolUse",
				"session_id": "recovery-test",
				"tool_use_id": "recovery-call",
				"tool_name": "Bash",
				"cwd": str(root),
				"tool_input": {"command": "opaque"},
			}

			before = attribute(payload, state_dir=state)

			self.assertEqual(before["status"], "pending", before)
			self.assertFalse(orphan.exists())
			self.assertFalse(conflict.exists())
			source.write_text("value = 2\n", encoding="utf-8")
			payload.update(hook_event_name="PostToolUse", tool_response={"exit_code": 0})
			after = attribute(payload, state_dir=state)
			self.assertEqual(after["status"], "attributed", after)
			self.assertEqual([item["path"] for item in after["files"]], ["source.py"])

	def test_pre_preserves_a_recent_incomplete_snapshot(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			state = base / "state"
			root = base / "project"
			root.mkdir()
			(root / ".git").mkdir()
			group = state / hashlib.sha256(str(root.resolve()).encode("utf-8")).hexdigest()
			group.mkdir(parents=True)
			pending = group / "pending.json"
			pending.write_text(
				json.dumps({"root": str(root.resolve()), "before": None}), encoding="utf-8"
			)
			conflict = group / ".conflict"
			conflict.touch()
			payload = {
				"hook_event_name": "PreToolUse",
				"session_id": "recovery-test",
				"tool_use_id": "next-call",
				"tool_name": "Bash",
				"cwd": str(root),
				"tool_input": {"command": "opaque"},
			}

			result = attribute(payload, state_dir=state)

			self.assertEqual(result["status"], "pending", result)
			self.assertTrue(pending.exists())
			self.assertTrue(conflict.exists())

	def test_pre_preserves_a_completed_snapshot_regardless_of_age(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			state = base / "state"
			root = base / "project"
			root.mkdir()
			(root / ".git").mkdir()
			group = state / hashlib.sha256(str(root.resolve()).encode("utf-8")).hexdigest()
			group.mkdir(parents=True)
			completed = group / "completed.json"
			completed.write_text(
				json.dumps({"root": str(root.resolve()), "before": {}}), encoding="utf-8"
			)
			os.utime(completed, (0, 0))
			payload = {
				"hook_event_name": "PreToolUse",
				"session_id": "recovery-test",
				"tool_use_id": "next-call",
				"tool_name": "Bash",
				"cwd": str(root),
				"tool_input": {"command": "opaque"},
			}

			result = attribute(payload, state_dir=state)

			self.assertEqual(result["status"], "pending", result)
			self.assertTrue(completed.exists())

	def test_session_end_clears_only_its_completed_snapshots(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			state = base / "state"
			root = base / "project"
			root.mkdir()
			group = state / hashlib.sha256(str(root.resolve()).encode("utf-8")).hexdigest()
			group.mkdir(parents=True)
			ended_path, live_path, incomplete_path, legacy_path = (
				group / "ended.json",
				group / "live.json",
				group / "incomplete.json",
				group / "legacy.json",
			)
			for path, document in (
				(ended_path, {"root": str(root), "session_id": "ended", "before": {}}),
				(live_path, {"root": str(root), "session_id": "live", "before": {}}),
				(incomplete_path, {"root": str(root), "session_id": "ended", "before": None}),
				(legacy_path, {"root": str(root), "before": {}}),
			):
				path.write_text(json.dumps(document), encoding="utf-8")
			background = state / "background"
			background.mkdir()
			background_state = background / "worker.json"
			background_state.write_text(
				json.dumps({"session_id": "ended", "before": {}}), encoding="utf-8"
			)
			conflict_group = group
			(conflict_group / ".conflict").touch()
			self.assertEqual(clear_session_snapshots(state, "ended"), 2)
			self.assertFalse(ended_path.exists())
			self.assertTrue(live_path.exists())
			self.assertFalse(incomplete_path.exists())
			self.assertTrue(legacy_path.exists())
			self.assertTrue(background_state.exists())
			self.assertTrue((conflict_group / ".conflict").exists())

	def test_session_end_removes_conflict_marker_after_last_owned_snapshot(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			state = base / "state"
			root = base / "project"
			root.mkdir()
			group = state / hashlib.sha256(str(root.resolve()).encode("utf-8")).hexdigest()
			group.mkdir(parents=True)
			(group / "ended.json").write_text(
				json.dumps({"root": str(root), "session_id": "ended", "before": {}}),
				encoding="utf-8",
			)
			(group / ".conflict").touch()
			self.assertEqual(clear_session_snapshots(state, "ended"), 1)
			self.assertFalse(group.exists())

	def test_session_end_event_cleans_owned_snapshot(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			state = base / "state"
			root = base / "project"
			root.mkdir()
			group = state / hashlib.sha256(str(root.resolve()).encode("utf-8")).hexdigest()
			group.mkdir(parents=True)
			owned = group / "owned.json"
			owned.write_text(
				json.dumps({"root": str(root), "session_id": "ended", "before": {}}),
				encoding="utf-8",
			)
			coordinate(
				{"hook_event_name": "SessionEnd", "session_id": "ended"},
				settings_path=base / "settings.json",
				state_dir=state,
			)
			self.assertFalse(owned.exists())

	def test_turn_completion_releases_abandoned_capture_and_allows_retry(self) -> None:
		for event in ("Stop", "Interrupt"):
			with self.subTest(event=event), tempfile.TemporaryDirectory() as directory:
				base = Path(directory)
				root, state = base / "project", base / "state"
				(root / ".git").mkdir(parents=True)
				payload = {
					"cwd": str(root),
					"hook_event_name": "PreToolUse",
					"session_id": "interrupted-session",
					"turn_id": "interrupted-turn",
					"tool_use_id": "abandoned-call",
					"tool_name": "Bash",
					"tool_input": {"command": "owned mutation"},
				}
				self.assertEqual(attribute(payload, state_dir=state)["status"], "pending")
				blocked = attribute({**payload, "tool_use_id": "overlap"}, state_dir=state)
				self.assertEqual(blocked["status"], "pending")
				with patch(
					"_shared.quality_event_snapshots.shell_snapshot_finished", return_value=True
				):
					coordinate(
						{**payload, "hook_event_name": event},
						settings_path=base / "settings.json",
						state_dir=state,
					)
				retry = {**payload, "turn_id": "retry-turn", "tool_use_id": "retry-call"}
				self.assertEqual(attribute(retry, state_dir=state)["status"], "pending")
				(root / "source.py").write_bytes(b"VALUE = 1\n")
				result = attribute(
					{**retry, "hook_event_name": "PostToolUse", "tool_response": {"exit_code": 0}},
					state_dir=state,
				)
				self.assertEqual(result["status"], "attributed")
				self.assertEqual([item["path"] for item in result["files"]], ["source.py"])

	def test_turn_cleanup_preserves_other_owners_and_legacy_captures(self) -> None:
		for event in ("Stop", "Interrupt", "SubagentStop"):
			with self.subTest(event=event), tempfile.TemporaryDirectory() as directory:
				base = Path(directory)
				state, root = base / "state", base / "project"
				group = state / hashlib.sha256(str(root).encode()).hexdigest()
				group.mkdir(parents=True)
				for name, session, turn in (
					("owned", "session", "finished"),
					("other-turn", "session", "active"),
					("other-session", "foreign", "finished"),
					("legacy", "session", None),
				):
					(group / f"{name}.json").write_text(
						json.dumps({"session_id": session, "turn_id": turn, "before": {}}),
						encoding="utf-8",
					)
				(group / ".conflict").touch()
				with patch(
					"_shared.quality_event_snapshots.shell_snapshot_finished", return_value=True
				):
					coordinate(
						{"hook_event_name": event, "session_id": "session", "turn_id": "finished"},
						settings_path=base / "settings.json",
						state_dir=state,
					)
				self.assertEqual((group / "owned.json").exists(), event == "SubagentStop")
				for name in ("other-turn", "other-session", "legacy"):
					self.assertTrue((group / f"{name}.json").exists())
				self.assertTrue((group / ".conflict").exists())

	def test_snapshot_excludes_git_metadata_but_not_untracked_files(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			root, state = base / "project", base / "state"
			(root / ".git").mkdir(parents=True)
			self.invoke(root, state, "PreToolUse")
			(root / ".git/index").write_bytes(b"metadata")
			(root / "untracked.py").write_bytes(b"value = 1\n")
			result = self.invoke(root, state, "PostToolUse", {"exit_code": 0})
			self.assertEqual(result["status"], "attributed")
			self.assertEqual([item["path"] for item in result["files"]], ["untracked.py"])

	def test_snapshot_ignores_provider_workspaces_but_keeps_neighbor_sources(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			root, state = base / "project", base / "state"
			self.invoke(root, state, "PreToolUse")
			workspace = root / ".quality-gate-edit-owned" / "source"
			workspace.mkdir(parents=True)
			(workspace / "copied.py").write_bytes(b"COPIED = 1\n")
			(root / ".quality-gate-edit.py").write_bytes(b"NEIGHBOR = 2\n")
			result = self.invoke(root, state, "PostToolUse", {"exit_code": 0})
			self.assertEqual(result["status"], "attributed", result)
			self.assertEqual([item["path"] for item in result["files"]], [".quality-gate-edit.py"])

	def test_snapshot_ignores_root_temp_but_tracks_nested_temp_sources(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			root, state = base / "project", base / "state"
			self.invoke(root, state, "PreToolUse")
			workspace = root / "temp" / "qg-owned" / "source"
			workspace.mkdir(parents=True)
			(workspace / "copy.py").write_bytes(b"COPIED = 1\n")
			project_data = root / "package" / "temp"
			project_data.mkdir(parents=True)
			(project_data / "source.py").write_bytes(b"SOURCE = 2\n")
			result = self.invoke(root, state, "PostToolUse", {"exit_code": 0})
			self.assertEqual(result["status"], "attributed", result)
			self.assertEqual([item["path"] for item in result["files"]], ["package/temp/source.py"])
