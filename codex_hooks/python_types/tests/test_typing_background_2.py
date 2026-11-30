from __future__ import annotations

from .typing_background_fixture import (
	Path,
	_TypingBackgroundBase,
	json,
	load_settings,
	monotonic,
	native_launcher,
	os,
	patch,
	settings_operation,
	tempfile,
	threading,
	typing_project_fixture,
	unittest,
)


@unittest.skipUnless(native_launcher().is_file(), "Verified release launcher required")
class TypingBackground2(_TypingBackgroundBase):
	def test_stale_consumer_never_delivers_old_finding_and_retry_is_bounded(self) -> None:
		from _shared.quality_background import BackgroundSession, collect, schedule

		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			environment, settings, request, _ = typing_project_fixture(base)
			root = Path(request["root"])
			marker, release = base / "request.json", base / "release"
			with patch.dict(
				os.environ,
				{
					**environment,
					"TYPING_FIXTURE_MARKER": str(marker),
					"TYPING_FIXTURE_WAIT": str(release),
				},
				clear=True,
			):
				schedule(
					root,
					request["files"],
					session=BackgroundSession(settings, base / "state", "stale"),
					deadline=monotonic() + 5,
				)
				first = self.wait_marker(marker)
				(root / "consumer.py").write_bytes(b"VALUE: str = 'changed'\n")
				release.touch()
				results = collect(
					session=BackgroundSession(settings, base / "state", "stale"),
					deadline=monotonic() + 10,
					drain=True,
				)
				self.assertEqual(
					[(item["status"], item.get("reason")) for item in results],
					[("unchecked", "stale_result")],
					self.state_diagnostic(base),
				)
				self.assertEqual(results[0]["findings"], [])
				self.assertNotEqual(self.wait_marker(marker)["event_id"], first["event_id"])

	def test_shutdown_cancels_and_reaps_without_delivering_an_old_result(self) -> None:
		from _shared.quality_background import BackgroundSession, cancel_session, collect, schedule

		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			environment, settings, request, _ = typing_project_fixture(base)
			marker, release = base / "request.json", base / "release"
			with patch.dict(
				os.environ,
				{
					**environment,
					"TYPING_FIXTURE_MARKER": str(marker),
					"TYPING_FIXTURE_WAIT": str(release),
				},
				clear=True,
			):
				schedule(
					Path(request["root"]),
					request["files"],
					session=BackgroundSession(settings, base / "state", "shutdown"),
					deadline=monotonic() + 5,
				)
				self.wait_marker(marker)
				self.assertEqual(
					cancel_session(
						session=BackgroundSession(settings, base / "state", "shutdown"),
						deadline=monotonic() + 5,
					),
					[],
				)
				release.touch()
				self.assertEqual(
					collect(
						session=BackgroundSession(settings, base / "state", "shutdown"),
						deadline=monotonic() + 5,
						drain=True,
					),
					[],
				)

	def test_new_edit_cancels_predecessor_and_keeps_both_files_and_deletion(self) -> None:
		from _shared.quality_background import BackgroundSession, collect, schedule

		from python_types.tests.result_fixture import file_hash

		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			environment, settings, request, _ = typing_project_fixture(base)
			root = Path(request["root"])
			marker, release = base / "request.json", base / "release"
			with patch.dict(
				os.environ,
				{
					**environment,
					"TYPING_FIXTURE_MARKER": str(marker),
					"TYPING_FIXTURE_WAIT": str(release),
				},
				clear=True,
			):
				self.assertEqual(
					schedule(
						root,
						request["files"],
						session=BackgroundSession(settings, base / "state", "replacement"),
						deadline=monotonic() + 5,
					)["status"],
					"pending",
				)
				first = self.wait_marker(marker)
				self.assertEqual(
					schedule(
						root,
						[{"path": "consumer.py", "sha256": file_hash(root / "consumer.py")}],
						session=BackgroundSession(settings, base / "state", "replacement"),
						deadline=monotonic() + 5,
					)["status"],
					"pending",
				)
				second = self.wait_marker(marker, first["event_id"])
				self.assertEqual(
					[item["path"] for item in second["files"]],
					["consumer.py", "deleted.py", "example.py"],
				)
				release.touch()
				self.assertEqual(
					collect(
						session=BackgroundSession(settings, base / "state", "replacement"),
						deadline=monotonic() + 10,
						drain=True,
					),
					[],
					self.state_diagnostic(base),
				)

	def test_disabling_pending_work_cancels_and_drains_without_findings(self) -> None:
		from _shared.quality_background import BackgroundSession, collect, schedule

		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			environment, settings, request, _ = typing_project_fixture(base)
			marker, release = base / "request.json", base / "release"
			with patch.dict(
				os.environ,
				{
					**environment,
					"TYPING_FIXTURE_MARKER": str(marker),
					"TYPING_FIXTURE_WAIT": str(release),
				},
				clear=True,
			):
				schedule(
					Path(request["root"]),
					request["files"],
					session=BackgroundSession(settings, base / "state", "disable"),
					deadline=monotonic() + 5,
				)
				self.wait_marker(marker)
				settings_operation(
					settings, "update", {**load_settings(settings)["current"], "enabled": []}
				)
				self.assertEqual(
					collect(
						session=BackgroundSession(settings, base / "state", "disable"),
						deadline=monotonic() + 5,
						drain=True,
					),
					[],
				)

	def test_edit_returns_while_reader_runs_and_drain_delivers_finding(self) -> None:
		from _shared.quality_background import BackgroundSession, collect, schedule

		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			environment, settings, request, _ = typing_project_fixture(base)
			root = Path(request["root"])
			marker, release = base / "request.json", base / "release"
			report_path = Path(environment["TYPING_FIXTURE_RESULT"])
			report = json.loads(report_path.read_text(encoding="utf-8"))
			report["status"] = report["components"][0]["status"] = "failed"
			report["components"][0]["diagnostics"] = [
				{"path": "consumer.py", "line": 1, "column": 1, "code": "assignment"}
			]
			report_path.write_text(json.dumps(report), encoding="utf-8")
			with patch.dict(
				os.environ,
				{
					**environment,
					"TYPING_FIXTURE_MARKER": str(marker),
					"TYPING_FIXTURE_WAIT": str(release),
				},
				clear=True,
			):
				pending = schedule(
					root,
					request["files"],
					session=BackgroundSession(settings, base / "state", "background-test"),
					deadline=monotonic() + 5,
				)
				self.assertEqual(pending["status"], "pending")
				limit = monotonic() + 5
				while not marker.exists() and monotonic() < limit:
					threading.Event().wait(0.01)
				self.assertTrue(marker.exists(), "The provider must start after schedule returns")
				self.assertEqual(
					collect(
						session=BackgroundSession(settings, base / "state", "background-test"),
						deadline=monotonic() + 2,
					),
					[],
				)
				release.touch()
				results = collect(
					session=BackgroundSession(settings, base / "state", "background-test"),
					deadline=monotonic() + 15,
					drain=True,
				)
				self.assertEqual(
					[(item["status"], item.get("reason")) for item in results],
					[("failed", None)],
					json.dumps(results),
				)
				self.assertEqual(
					results[0]["findings"],
					[{"path": "consumer.py", "line": 1, "column": 1, "rule": "assignment"}],
				)
				self.assertEqual(
					collect(
						session=BackgroundSession(settings, base / "state", "background-test"),
						deadline=monotonic() + 2,
						drain=True,
					),
					[],
				)
