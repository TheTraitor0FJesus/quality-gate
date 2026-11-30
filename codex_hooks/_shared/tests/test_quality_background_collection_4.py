from __future__ import annotations

from .quality_background_collection_fixture import (
	BackgroundSession,
	Path,
	_BackgroundCollectionBase,
	cancel_session,
	hashlib,
	monotonic,
	owned_directory,
	patch,
	read,
	schedule,
	tempfile,
)


class BackgroundCollection4(_BackgroundCollectionBase):
	def test_session_cancellation_continues_after_one_root_fails(self) -> None:
		with tempfile.TemporaryDirectory() as temporary_directory:
			base = Path(temporary_directory)
			settings_path = base / "python-quality.json"
			state_dir = base / "state"
			self.configure_types(settings_path)
			session = BackgroundSession(settings_path, state_dir, "cancel-roots")
			roots = [base / name for name in ("project-a", "project-b", "project-c")]
			with patch("_shared.quality_background.launch"):
				for root in roots:
					root.mkdir()
					source = root / "example.py"
					content = b"VALUE: int = 1\n"
					source.write_bytes(content)
					result = schedule(
						root,
						[{"path": source.name, "sha256": hashlib.sha256(content).hexdigest()}],
						session=session,
						deadline=monotonic() + 5,
					)
					self.assertEqual(result["status"], "pending", result)

			def fail_one_root(state_directory: Path, root: str | Path) -> Path:
				if Path(root).name == roots[1].name:
					raise ValueError("background_state_links")
				return owned_directory(state_directory, Path(root))

			visited: list[Path] = []

			def record_and_fail_one_root(state_directory: Path, root: str | Path) -> Path:
				visited.append(Path(root))
				return fail_one_root(state_directory, root)

			with patch(
				"_shared.quality_background.state.owned_directory",
				side_effect=record_and_fail_one_root,
			):
				reports = cancel_session(session=session, deadline=monotonic() + 5)

			self.assertEqual(
				{root.name for root in visited},
				{root.name for root in roots},
			)
			self.assertEqual(
				[(report["status"], report.get("reason")) for report in reports],
				[("unchecked", "background_state_links")],
			)
			self.assertEqual(
				[
					read(owned_directory(state_dir, root) / "latest.json")["status"]
					for root in roots
				],
				["retired", "pending", "retired"],
			)
