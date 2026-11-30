from __future__ import annotations

from .quality_events_fixture import (
	_ShellDeadlineBase,
	attribute,
	chain,
	coordinate,
	patch,
	repeat,
	settings_operation,
)


class ShellDeadline(_ShellDeadlineBase):
	def test_standalone_capture_can_finish_after_half_a_second(self) -> None:
		clock = chain([100.0], repeat(100.75))
		with patch("_shared.quality_event_snapshots.monotonic", side_effect=clock):
			result = attribute(self.payload, state_dir=self.base / "state")
		self.assertEqual(result["status"], "pending", result)

	def test_expired_supplied_deadline_remains_unchecked(self) -> None:
		with patch("_shared.quality_event_snapshots.monotonic", return_value=100.75):
			result = attribute(self.payload, state_dir=self.base / "state", deadline=100.5)
		self.assertEqual(result["status"], "unchecked", result)
		self.assertEqual(result["reason"], "snapshot_limit")

	def test_post_capture_uses_its_supplied_deadline(self) -> None:
		with patch("_shared.quality_event_snapshots.monotonic", return_value=100.0):
			before = attribute(self.payload, state_dir=self.base / "state", deadline=101.0)
		self.assertEqual(before["status"], "pending", before)
		self.payload.update(hook_event_name="PostToolUse", tool_response={"exit_code": 0})
		with patch("_shared.quality_event_snapshots.monotonic", return_value=100.75):
			after = attribute(self.payload, state_dir=self.base / "state", deadline=100.5)
		self.assertEqual(after["status"], "unchecked", after)
		self.assertEqual(after["reason"], "snapshot_limit")

	def test_coordinator_shares_its_remaining_budget_with_capture(self) -> None:
		settings = self.base / "settings.json"
		settings_operation(settings, "init")
		settings_operation(
			settings,
			"update",
			{
				"baseline_release": "v2.4.2",
				"provider_release": "v9.0.0",
				"enabled": ["ruff"],
				"budget_seconds": 0.1,
			},
		)
		with (
			patch("_shared.quality_coordinator.monotonic", return_value=100.0),
			patch("_shared.quality_event_snapshots.monotonic", return_value=100.75),
		):
			result = coordinate(self.payload, settings_path=settings, state_dir=self.base / "state")
		assert result is not None
		self.assertIn("attribution UNCHECKED", result["hookSpecificOutput"]["additionalContext"])
