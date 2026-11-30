from __future__ import annotations

from .quality_events_fixture import Path, _ShellEventsBase, tempfile


class ShellEvents2(_ShellEventsBase):
	def test_shell_detects_modified_untracked_and_deleted_content(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			root, state = base / "project", base / "state"
			root.mkdir()
			(root / "before.py").write_bytes(b"value = 1\n")
			(root / "gone.py").write_bytes(b"value = 2\n")
			before = self.invoke(root, state, "PreToolUse")
			self.assertEqual(before["status"], "pending")
			(root / "before.py").write_bytes(b"value = 3\n")
			(root / "new ü.py").write_bytes(b"value = 4\n")
			(root / "gone.py").unlink()
			after = self.invoke(root, state, "PostToolUse", {"exit_code": 0})
			self.assertEqual(after["status"], "attributed")
			self.assertEqual(
				{item["path"]: item["operation"] for item in after["files"]},
				{"before.py": "modified", "new ü.py": "added", "gone.py": "deleted"},
			)
			self.assertEqual(list(state.rglob("*.json")), [])

	def test_read_only_shell_has_no_touched_files(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			root, state = base / "project", base / "state"
			root.mkdir()
			(root / "same.py").write_bytes(b"value = 1\n")
			self.invoke(root, state, "PreToolUse")
			result = self.invoke(root, state, "PostToolUse", {"exit_code": 0})
			self.assertEqual(result["status"], "attributed")
			self.assertEqual(result["files"], [])

	def test_shell_without_before_snapshot_cannot_claim_coverage(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			root = base / "project"
			root.mkdir()
			for code in (0, 1):
				with self.subTest(code=code):
					result = self.invoke(root, base / "state", "PostToolUse", {"exit_code": code})
					self.assertEqual(result["status"], "unchecked")
					self.assertEqual(result["reason"], "snapshot_missing")

	def test_failed_shell_without_changes_needs_no_edit_verification(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			root, state = base / "project", base / "state"
			self.invoke(root, state, "PreToolUse")
			result = self.invoke(root, state, "PostToolUse", {"exit_code": 1})
			self.assertEqual(result["status"], "not_applicable")
			self.assertEqual(result["files"], [])
			self.assertEqual(list(state.rglob("*.json")), [])

	def test_failed_shell_reports_partial_changes_without_claiming_success(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			root, state = base / "project", base / "state"
			root.mkdir()
			self.invoke(root, state, "PreToolUse")
			(root / "partial.py").write_bytes(b"value = 1\n")
			result = self.invoke(root, state, "PostToolUse", {"exit_code": 1})
			self.assertEqual(result["status"], "unchecked")
			self.assertEqual(result["reason"], "mutation_failed")
			self.assertEqual(result["files"][0]["path"], "partial.py")
