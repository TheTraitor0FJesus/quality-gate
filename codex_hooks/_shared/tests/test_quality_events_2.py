from __future__ import annotations

from .quality_events_fixture import (
	MAX_SNAPSHOT_BYTES,
	Path,
	_SnapshotLimitsBase,
	attribute,
	snapshot_tree,
	tempfile,
)


class SnapshotLimits(_SnapshotLimitsBase):
	def test_snapshot_byte_limit_is_aggregate_and_includes_its_boundary(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			root = base / "project"
			root.mkdir()
			(root / ".git").mkdir()
			for number in range(2):
				with (root / f"{number}.bin").open("wb") as stream:
					stream.truncate(16 * 1024 * 1024)
			payload = {
				"hook_event_name": "PreToolUse",
				"session_id": "byte-limit-test",
				"tool_use_id": "limit-01",
				"tool_name": "Bash",
				"cwd": str(root),
				"tool_input": {"command": "opaque"},
			}
			before = attribute(payload, state_dir=base / "state")
			self.assertEqual(before["status"], "pending", before)
			payload.update(hook_event_name="PostToolUse", tool_response={"exit_code": 0})
			after = attribute(payload, state_dir=base / "state")
			self.assertEqual(after["status"], "attributed", after)
			self.assertEqual(after["files"], [])
			(root / "overflow.bin").write_bytes(b"x")
			payload.update(hook_event_name="PreToolUse", tool_use_id="limit-02")
			overflow = attribute(payload, state_dir=base / "state")
			self.assertEqual(overflow["status"], "unchecked", overflow)
			self.assertEqual(overflow["reason"], "snapshot_limit")

	def test_generated_python_caches_do_not_consume_snapshot_budget(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			root, state = base / "project", base / "state"
			(root / ".git").mkdir(parents=True)
			generated = (
				".mypy_cache",
				".pytest_cache",
				".ruff_cache",
				"__pycache__",
				".venv",
				".quality-gate-tmp",
			)
			for directory_name in generated:
				generated_dir = root / directory_name
				generated_dir.mkdir()
				(generated_dir / "generated.bin").write_bytes(
					b"x" * (MAX_SNAPSHOT_BYTES // len(generated) + 1)
				)
			(root / "source.py").write_bytes(b"value = 1\n")
			payload = {
				"hook_event_name": "PreToolUse",
				"session_id": "cache-budget-test",
				"tool_use_id": "cache-budget-call",
				"tool_name": "Bash",
				"cwd": str(root),
				"tool_input": {"command": "opaque"},
			}
			before = attribute(payload, state_dir=state)
			self.assertEqual(before["status"], "pending", before)
			(root / "source.py").write_bytes(b"value = 2\n")
			payload.update(hook_event_name="PostToolUse", tool_response={"exit_code": 0})
			after = attribute(payload, state_dir=state)
			self.assertEqual(after["status"], "attributed", after)
			self.assertEqual([item["path"] for item in after["files"]], ["source.py"])

	def test_generated_cache_entries_do_not_consume_entry_budget(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory)
			cache = root / ".mypy_cache"
			cache.mkdir()
			for index in range(4100):
				(cache / f"entry-{index}.bin").touch()
			self.assertEqual(snapshot_tree(root), {})
