from __future__ import annotations

from .quality_install_fixture import (
	Path,
	_NativeLauncherSelectionBase,
	native_launcher,
	patch,
	sys,
	tempfile,
)


class NativeLauncherSelection(_NativeLauncherSelectionBase):
	def test_paused_receipt_skips_registered_events_and_legacy_post_edit(self) -> None:
		from _shared.quality_coordinator import main
		from _shared.quality_install import route_post_edit

		for state in ("active", "prepared"):
			with (
				self.subTest(state=state),
				patch(
					"_shared.quality_install.load_receipt",
					return_value={"state": state, "paused": True},
				),
				patch("_shared.quality_coordinator.read_event") as read,
				patch("_shared.codex_hook_adapter.load_payload") as legacy,
				patch.object(sys, "argv", ["coordinator", "--registered"]),
			):
				self.assertEqual(main(), 0)
				route_post_edit(Path("home"))
				read.assert_not_called()
				legacy.assert_not_called()

	def test_isolated_codex_home_uses_the_checkout_launcher(self) -> None:
		with (
			tempfile.TemporaryDirectory() as directory,
			patch.dict("os.environ", {"CODEX_HOME": directory}),
		):
			expected = Path(__file__).resolve().parents[1] / "native_quality_gate.py"
			self.assertEqual(native_launcher(), expected)
