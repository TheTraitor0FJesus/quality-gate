from __future__ import annotations

from .quality_background_collection_fixture import (
	Any,
	BackgroundSession,
	Path,
	_BackgroundCollectionBase,
	_finding_signature,
	_visible_reports,
	background_state,
	cancel_all,
	collect,
	deliver,
	errno,
	feedback,
	hashlib,
	identity,
	load_settings,
	monotonic,
	os,
	owned_directory,
	patch,
	read,
	schedule,
	settings_operation,
	tempfile,
	unchecked,
	unittest,
	write,
)


class BackgroundCollection(_BackgroundCollectionBase):
	def test_delivered_unchecked_result_retains_host_input_paths(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			settings_path, state_dir = base / "settings.json", base / "state"
			self.configure_types(settings_path)
			settings = load_settings(settings_path)["current"]
			root = base / "project"
			root.mkdir()
			(root / "example.py").write_bytes(b"VALUE = 1\n")
			session = BackgroundSession(
				settings_path,
				state_dir,
				"input-scope",
				{
					"session_id": "input-scope",
					"turn_id": "origin-turn",
					"tool_use_id": "origin-call",
				},
			)
			# Control process launch; exercise real scheduling, persistence and delivery.
			with patch("_shared.quality_background.launch"):
				schedule(
					root,
					[{"path": "example.py", "sha256": hashlib.sha256(b"VALUE = 1\n").hexdigest()}],
					session=session,
					deadline=monotonic() + 5,
				)
			owned = owned_directory(state_dir, root)
			document = read(owned / "latest.json")
			document.update(
				status="completed",
				wire=None,
				report=unchecked("dependencies"),
				failure_errno=13,
				failure_winerror=5,
			)
			write(owned / "latest.json", document)
			result = deliver(
				owned, document, identity("input-scope"), session, settings, monotonic() + 5
			)
			assert result is not None
			self.assertEqual(result[0]["input_paths"], ["example.py"])
			self.assertEqual(result[0]["reason"], "dependencies")
			self.assertEqual(result[0]["diagnostic"]["errno"], 13)
			self.assertEqual(result[0]["diagnostic"]["winerror"], 5)
			self.assertEqual(result[0]["diagnostic"]["operation"], "background_worker")
			self.assertEqual(result[0]["event"]["tool_use_id"], "origin-call")
			self.assertEqual(result[0]["background_event_id"], document["request"]["event_id"])

	def test_rollback_cancels_history_beyond_one_session_limit_and_deleted_projects(self) -> None:
		with tempfile.TemporaryDirectory() as temporary_directory:
			base = Path(temporary_directory)
			settings_path = base / "python-quality.json"
			self.configure_types(settings_path)
			foreign_settings = base / "other-settings.json"
			settings_operation(foreign_settings, "init")
			settings_operation(foreign_settings, "update", load_settings(settings_path)["current"])
			state_dir = base / "state"
			latest_paths = []
			content = b"VALUE: int = 1\n"
			with patch("_shared.quality_background.launch"):
				for index in range(background_state.MAX_ROOTS + 2):
					root = base / f"project-{index}"
					root.mkdir()
					(root / "example.py").write_bytes(content)
					owner = foreign_settings if index == 0 else settings_path
					queued = schedule(
						root,
						[{"path": "example.py", "sha256": hashlib.sha256(content).hexdigest()}],
						session=BackgroundSession(owner, state_dir, f"session-{index}"),
						deadline=monotonic() + 5,
					)
					self.assertEqual(queued["status"], "pending")
					latest_paths.append(owned_directory(state_dir, root) / "latest.json")
					if index == 1:
						(root / "example.py").unlink()
						root.rmdir()
			cancel_all(settings_path=settings_path, state_dir=state_dir, deadline=monotonic() + 5)
			self.assertEqual(read(latest_paths[0])["status"], "pending")
			self.assertTrue(all(read(path)["status"] == "retired" for path in latest_paths[1:]))

	def test_rollback_observes_its_deadline_before_reading_history(self) -> None:
		with tempfile.TemporaryDirectory() as temporary_directory:
			base = Path(temporary_directory)
			latest = base / "state/background/roots/project/latest.json"
			latest.parent.mkdir(parents=True)
			latest.write_bytes(b"{}")
			with (
				patch("_shared.quality_background.state.read") as read_state,
				self.assertRaisesRegex(background_state.DeadlineError, "deadline"),
			):
				cancel_all(
					settings_path=base / "python-quality.json",
					state_dir=base / "state",
					deadline=monotonic() - 1,
				)
			read_state.assert_not_called()

	def test_rollback_reports_corrupt_history_instead_of_claiming_cleanup(self) -> None:
		with tempfile.TemporaryDirectory() as temporary_directory:
			base = Path(temporary_directory)
			latest = base / "state/background/roots/project/latest.json"
			latest.parent.mkdir(parents=True)
			latest.write_bytes(b"{}")
			with self.assertRaisesRegex(ValueError, "invalid_background_state"):
				cancel_all(
					settings_path=base / "python-quality.json",
					state_dir=base / "state",
					deadline=monotonic() + 5,
				)

	def test_collection_stops_at_deadline_between_roots(self) -> None:
		with tempfile.TemporaryDirectory() as temporary_directory:
			base = Path(temporary_directory)
			settings_path = base / "python-quality.json"
			self.configure_types(settings_path)
			roots = [base / "project-a", base / "project-b"]
			with (
				patch("_shared.quality_background.state.roots_for", return_value=roots),
				patch(
					"_shared.quality_background.state.owned_directory",
					side_effect=lambda _, root: root,
				),
				patch("_shared.quality_background.collect_root", return_value=None) as collect_root,
				patch("_shared.quality_background.monotonic", side_effect=[0.0, 2.0]),
			):
				reports = collect(
					session=BackgroundSession(settings_path, base / "state", "deadline-profile"),
					deadline=1.0,
				)
		self.assertEqual(collect_root.call_count, 1)
		self.assertEqual(
			reports,
			[
				{
					"check": "background",
					"status": "unchecked",
					"reason": "deadline",
					"diagnostic": {"operation": "background_collect", "phase": "background"},
				}
			],
		)

	def test_state_read_deadline_is_reported_to_the_agent(self) -> None:
		with tempfile.TemporaryDirectory() as temporary_directory:
			base = Path(temporary_directory)
			settings_path = base / "python-quality.json"
			self.configure_types(settings_path)
			with patch(
				"_shared.quality_background.state.roots_for",
				side_effect=background_state.DeadlineError("deadline"),
			):
				reports = collect(
					session=BackgroundSession(settings_path, base / "state", "expired-state"),
					deadline=monotonic() + 1,
				)
		self.assertEqual(reports[0]["check"], "background")
		self.assertEqual(reports[0]["status"], "unchecked")
		self.assertEqual(reports[0]["reason"], "deadline")
		self.assertEqual(reports[0]["diagnostic"]["operation"], "background_collect")

	@unittest.skipUnless(os.name == "nt", "Windows sharing-violation deadline")
	def test_state_read_retry_is_bounded_by_collection_deadline(self) -> None:
		with tempfile.TemporaryDirectory() as temporary_directory:
			path = Path(temporary_directory) / "latest.json"
			path.write_text('{"schema": 1}', encoding="utf-8")
			sharing_violation = PermissionError(errno.EACCES, "sharing violation", str(path))
			with (
				patch(
					"_shared.quality_background_state.monotonic",
					side_effect=[0.0, 0.0, 0.02],
				),
				patch("_shared.quality_background_state.sleep") as wait,
				patch.object(Path, "open", side_effect=sharing_violation),
				self.assertRaisesRegex(TimeoutError, "deadline"),
			):
				background_state.read(path, deadline=0.01)
			wait.assert_called_once_with(0.01)

	def test_later_corrupt_root_does_not_lose_or_block_other_deliveries(self) -> None:
		with tempfile.TemporaryDirectory() as temporary_directory:
			base = Path(temporary_directory)
			state_dir = base / "state"
			settings_path = base / "python-quality.json"
			self.configure_types(settings_path)
			session = "multi-project"
			roots = []
			latest_paths = []
			with patch("_shared.quality_background.launch") as launch:
				for name in ("project-a", "project-b", "project-c"):
					root = base / name
					root.mkdir()
					source = root / "example.py"
					content = b"VALUE: int = 1\n"
					source.write_bytes(content)
					result = schedule(
						root,
						[
							{
								"path": source.name,
								"sha256": hashlib.sha256(content).hexdigest(),
							}
						],
						session=BackgroundSession(settings_path, state_dir, session),
						deadline=monotonic() + 5,
					)
					self.assertEqual(result["status"], "pending")
					directory = owned_directory(state_dir, root)
					latest = directory / "latest.json"
					document = read(latest)
					document.update(
						status="completed",
						wire=None,
						report=unchecked("provider_failure"),
					)
					write(latest, document)
					roots.append(root)
					latest_paths.append(latest)
			self.assertEqual(launch.call_count, 3)

			corrupt_path = latest_paths[1]
			valid_state = corrupt_path.read_bytes()
			corrupt_path.write_text("{", encoding="utf-8")
			try:
				reports = collect(
					session=BackgroundSession(settings_path, state_dir, session),
					deadline=monotonic() + 5,
					drain=True,
				)
				self.assertEqual(
					[(report["status"], report.get("reason")) for report in reports],
					[
						("unchecked", "provider_failure"),
						("unchecked", "invalid_background_state"),
						("unchecked", "provider_failure"),
					],
				)
				audience = identity(session)
				for latest in (latest_paths[0], latest_paths[2]):
					self.assertIn(audience, read(latest)["acknowledged"])
			finally:
				corrupt_path.write_bytes(valid_state)

			recovered = collect(
				session=BackgroundSession(settings_path, state_dir, session),
				deadline=monotonic() + 5,
				drain=True,
			)
			self.assertEqual(
				[(report["status"], report.get("reason")) for report in recovered],
				[("unchecked", "provider_failure")],
			)
			self.assertIn(identity(session), read(latest_paths[1])["acknowledged"])

	def test_repeated_failed_results_remain_visible_during_drain(self) -> None:
		with tempfile.TemporaryDirectory() as temporary_directory:
			base = Path(temporary_directory)
			settings_path = base / "python-quality.json"
			state_dir = base / "state"
			self.configure_types(settings_path)
			root = base / "project"
			root.mkdir()
			source = root / "example.py"
			content = b"VALUE: int = 1\n"
			source.write_bytes(content)
			session = BackgroundSession(settings_path, state_dir, "repeated-failure")
			failed_report = {
				"check": "types",
				"status": "failed",
				"findings": [
					{"path": "example.py", "line": 1, "column": 1, "rule": "attr-defined"}
				],
			}

			def complete_failure() -> None:
				latest = owned_directory(state_dir, root) / "latest.json"
				document = read(latest)
				document.update(
					status="completed",
					wire={"status": "failed"},
					report=None,
					engine_identity="current-engine",
				)
				write(latest, document)

			collected: list[list[dict[str, Any]]] = []
			with patch("_shared.quality_background.launch"):
				for _ in range(2):
					schedule(
						root,
						[{"path": source.name, "sha256": hashlib.sha256(content).hexdigest()}],
						session=session,
						deadline=monotonic() + 5,
					)
					complete_failure()
					with (
						patch(
							"_shared.quality_background_validation.release_inventory",
							return_value=[],
						),
						patch(
							"_shared.quality_background_validation.digest",
							return_value="current-engine",
						),
						patch(
							"_shared.quality_background_validation.validate_result",
							return_value=failed_report,
						),
					):
						reports = collect(session=session, deadline=monotonic() + 5, drain=True)
					collected.append(reports)
		self.assertEqual(collected[0], [{**failed_report, "root": str(root)}])
		self.assertEqual(
			collected[1],
			[
				{
					"check": "types",
					"status": "failed",
					"reason": "repeated_findings",
					"findings": [],
				}
			],
		)
		result = feedback("PostToolUse", collected[1])
		assert result is not None
		self.assertIn(
			"types FAILED: unchanged findings remain",
			result["hookSpecificOutput"]["additionalContext"],
		)

	def test_secret_waiver_resets_the_delivered_finding_signature(self) -> None:
		failed = {
			"check": "secrets",
			"status": "failed",
			"files": [
				{
					"path": "example.py",
					"findings": [
						{
							"check_id": "secrets.candidate",
							"line": 1,
							"fingerprint": "a" * 64,
							"status": "failed",
						}
					],
				}
			],
		}
		waived = {
			"check": "secrets",
			"status": "waived",
			"files": [
				{
					"path": "example.py",
					"findings": [
						{
							"check_id": "secrets.candidate",
							"line": 1,
							"fingerprint": "a" * 64,
							"status": "waived",
						}
					],
				}
			],
		}
		document: dict[str, Any] = {
			"checks": ["secrets"],
			"request": {"event_id": "waiver-transition"},
			"last_findings": {"audience": {}},
		}
		persisted: dict[str, Any] = {}

		def acknowledge(
			_directory: Path,
			_event: str,
			audience: str,
			signatures: dict[str, dict[str, list[str]] | list[str] | None],
			*,
			deadline: float | None = None,
		) -> bool:
			for check, value in signatures.items():
				if value is None:
					persisted.pop(check, None)
				elif check in {"ruff", "secrets", "builtin_secrets"}:
					if not isinstance(value, dict):
						persisted.pop(check, None)
						continue
					paths = dict(persisted.get(check, {}))
					for path, current in value.items():
						if current:
							paths[path] = current
						else:
							paths.pop(path, None)
					if paths:
						persisted[check] = paths
					else:
						persisted.pop(check, None)
				else:
					persisted[check] = value
			return True

		with patch("_shared.quality_background.acknowledge", side_effect=acknowledge):
			first = _visible_reports([failed], document, Path("."), "audience", False)
			document["last_findings"]["audience"] = dict(persisted)
			cleared = _visible_reports([waived], document, Path("."), "audience", False)
			self.assertNotIn("secrets", persisted)
			document["last_findings"]["audience"] = dict(persisted)
			restored = _visible_reports([failed], document, Path("."), "audience", False)

		self.assertEqual(first, [failed])
		self.assertEqual(cleared, [waived])
		self.assertEqual(restored, [failed])
		self.assertEqual(
			persisted["secrets"],
			_finding_signature("secrets", failed),
		)
