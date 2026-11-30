from __future__ import annotations

from .quality_background_collection_fixture import (
	Any,
	BackgroundSession,
	Path,
	_BackgroundCollectionBase,
	_release_bound,
	_retry_if_stale,
	_validate_builtin,
	_validate_ruff,
	_validate_secrets,
	background_state,
	deliver,
	hashlib,
	identity,
	load_settings,
	monotonic,
	owned_directory,
	patch,
	read,
	schedule,
	settings_operation,
	tempfile,
	write,
)


class BackgroundCollection3(_BackgroundCollectionBase):
	def test_invalid_builtin_result_and_io_errors_do_not_trigger_stale_retry(self) -> None:
		with tempfile.TemporaryDirectory() as temporary_directory:
			root = Path(temporary_directory)
			source = root / "example.py"
			content = b"VALUE: int = 1\n"
			source.write_bytes(content)
			request = {
				"root": str(root.resolve()),
				"files": [{"path": source.name, "sha256": hashlib.sha256(content).hexdigest()}],
			}
			deadline = monotonic() + 5
			invalid = _validate_builtin(
				{
					"check": "builtin_secrets",
					"status": "failed",
					"files": [{"path": "other.py", "line": 1, "check_id": "secrets.builtin"}],
				},
				request,
				deadline,
			)
			with patch(
				"_shared.quality_background_validation._fresh_inputs", side_effect=OSError("io")
			):
				io_error = _validate_builtin(
					{"check": "builtin_secrets", "status": "passed", "files": []},
					request,
					deadline,
				)
			document = {
				"retry": 0,
				"request": request,
				"session_id": "builtin-invalid-result",
				"checks": ["secrets"],
			}
			session = BackgroundSession(
				Path("settings.json"), Path("state"), "builtin-invalid-result"
			)
			with patch("_shared.quality_background.schedule") as schedule:
				for report, reason in ((invalid, "invalid_provider_result"), (io_error, "io")):
					self.assertEqual(report["reason"], reason)
					self.assertIsNone(_retry_if_stale([report], document, session, deadline))
			schedule.assert_not_called()

	def test_stale_adapter_results_keep_reason_for_bounded_retry(self) -> None:
		from python_quality.check import unchecked as ruff_unchecked
		from secret_scan.results import unchecked as secret_unchecked

		ruff_stale = ruff_unchecked("stale_result", phase="validate")
		secret_stale = secret_unchecked("stale_result")
		request = {"root": "C:/project", "files": [{"path": "example.py", "sha256": "a" * 64}]}
		settings = {"provider_release": "v3.2.0", "baseline_release": "v2.4.2"}
		deadline = monotonic() + 5
		with (
			patch("python_quality.check.validate_result", return_value=ruff_stale),
			patch("secret_scan.results.validate_result", return_value=secret_stale),
		):
			validated_ruff = _validate_ruff(ruff_stale, request, settings, deadline, {})
			validated_secrets = _validate_secrets(secret_stale, request, settings, deadline, {})

		self.assertEqual(validated_ruff["reason"], "stale_result")
		self.assertEqual(validated_secrets["reason"], "stale_result")
		document = {
			"retry": 0,
			"request": request,
			"session_id": "bounded-retry",
			"checks": ["ruff", "secrets"],
		}
		session = BackgroundSession(Path("settings.json"), Path("state"), "bounded-retry")
		with (
			patch("_shared.quality_background.current_inputs", return_value=request["files"]),
			patch(
				"_shared.quality_background.schedule", return_value={"status": "pending"}
			) as schedule,
		):
			retry = _retry_if_stale(
				[validated_ruff, validated_secrets], document, session, deadline
			)
		self.assertEqual(retry, {"status": "pending"})
		self.assertEqual(schedule.call_args.kwargs["retry"], 1)
		self.assertEqual(schedule.call_args.kwargs["checks"], ["ruff", "secrets"])

	def test_schedule_retains_the_selected_composite_checks(self) -> None:
		with tempfile.TemporaryDirectory() as temporary_directory:
			base = Path(temporary_directory)
			settings_path = base / "python-quality.json"
			state_dir = base / "state"
			self.configure_types(settings_path)
			settings_operation(
				settings_path,
				"update",
				{
					**load_settings(settings_path)["current"],
					"enabled": ["ruff", "secrets", "types"],
				},
			)
			root = base / "project"
			root.mkdir()
			source = root / "example.py"
			content = b"VALUE: int = 1\n"
			source.write_bytes(content)
			session = BackgroundSession(settings_path, state_dir, "composite-checks")
			deadline = monotonic() + 5
			with (
				patch("_shared.quality_background.launch"),
				patch(
					"_shared.quality_background.state.subscribe",
					wraps=background_state.subscribe,
				) as subscribe,
			):
				result = schedule(
					root,
					[{"path": source.name, "sha256": hashlib.sha256(content).hexdigest()}],
					session=session,
					deadline=deadline,
					checks=["ruff", "secrets", "types"],
				)
				other = root / "consumer.py"
				other_content = b"CONSUMER: int = 2\n"
				other.write_bytes(other_content)
				replacement = schedule(
					root,
					[
						{
							"path": other.name,
							"sha256": hashlib.sha256(other_content).hexdigest(),
						}
					],
					session=session,
					deadline=monotonic() + 5,
				)
			document = read(owned_directory(state_dir, root) / "latest.json")
		self.assertEqual(result, {"check": "background", "status": "pending"})
		self.assertEqual(replacement, {"check": "background", "status": "pending"})
		self.assertEqual(subscribe.call_args_list[0].kwargs["deadline"], deadline)
		self.assertEqual(document["checks"], ["ruff", "secrets", "types"])
		self.assertEqual(
			[item["path"] for item in document["request"]["files"]],
			["consumer.py", "example.py"],
		)

	def test_full_scope_not_applicable_reports_reach_the_release_validators(self) -> None:
		with tempfile.TemporaryDirectory() as temporary_directory:
			root = Path(temporary_directory)
			excluded = root / "excluded.py"
			excluded.write_bytes(b"VALUE: int = 1\n")
			excluded_request = {
				"root": str(root.resolve()),
				"files": [
					{
						"path": excluded.name,
						"sha256": hashlib.sha256(excluded.read_bytes()).hexdigest(),
					}
				],
			}
			ruff_provider = {
				"schema": 1,
				"status": "not_applicable",
				"reason": None,
				"files": [{"path": excluded.name, "status": "not_applicable"}],
			}
			ruff_normalized: dict[str, Any] = {
				"check": "ruff",
				"status": "not_applicable",
				"reason": None,
				"files": [],
				"selections": [],
			}
			with patch(
				"python_quality.check.validate_result", return_value=ruff_normalized
			) as validate_ruff:
				ruff_result = _validate_ruff(
					ruff_provider,
					excluded_request,
					{"provider_release": "v3.2.0"},
					monotonic() + 5,
					{},
				)
		self.assertEqual(ruff_result, ruff_normalized)
		validate_ruff.assert_called_once()

		with tempfile.TemporaryDirectory() as temporary_directory:
			root = Path(temporary_directory)
			empty_file = root / "empty.py"
			empty_file.write_bytes(b"")
			secret_request = {
				"root": str(root.resolve()),
				"files": [
					{
						"path": empty_file.name,
						"sha256": hashlib.sha256(b"").hexdigest(),
					}
				],
			}
			secret_provider = {
				"schema": 1,
				"check": "secrets",
				"check_id": "secrets.candidate",
				"status": "not_applicable",
				"reason": None,
				"files": [{"path": empty_file.name, "status": "not_applicable"}],
			}
			secret_normalized: dict[str, Any] = {
				"check": "secrets",
				"status": "not_applicable",
				"reason": None,
				"files": [],
				"selections": [],
			}
			with patch(
				"secret_scan.results.validate_result", return_value=secret_normalized
			) as validate_secrets:
				secret_result = _validate_secrets(
					secret_provider,
					secret_request,
					{"baseline_release": "v2.4.2", "provider_release": "v3.2.0"},
					monotonic() + 5,
					{},
				)
		self.assertEqual(secret_result, secret_normalized)
		validate_secrets.assert_called_once()

	def test_composite_delivery_revalidates_and_deduplicates_each_reader(self) -> None:
		with tempfile.TemporaryDirectory() as temporary_directory:
			base = Path(temporary_directory)
			settings_path = base / "python-quality.json"
			state_dir = base / "state"
			self.configure_types(settings_path)
			settings_operation(
				settings_path,
				"update",
				{
					**load_settings(settings_path)["current"],
					"enabled": ["ruff", "secrets"],
				},
			)
			settings = load_settings(settings_path)["current"]
			root = base / "project"
			root.mkdir()
			source = root / "example.py"
			content = b"VALUE: int = 1\n"
			source.write_bytes(content)
			session = BackgroundSession(settings_path, state_dir, "composite-delivery")
			ruff_report = {
				"check": "ruff",
				"status": "failed",
				"files": [
					{
						"path": source.name,
						"status": "failed",
						"format": "passed",
						"findings": [
							{
								"check_id": "ruff",
								"rule": "F821",
								"line": 1,
								"column": 1,
							}
						],
					}
				],
			}
			secret_report = {
				"check": "secrets",
				"status": "failed",
				"files": [
					{
						"path": source.name,
						"findings": [
							{
								"check_id": "secrets.candidate",
								"line": 1,
								"fingerprint": "b" * 64,
								"status": "failed",
							}
						],
					}
				],
			}
			builtin_report = {
				"check": "builtin_secrets",
				"status": "failed",
				"files": [{"path": source.name, "line": 1, "check_id": "secrets.builtin"}],
			}
			wire = {
				"schema": 1,
				"results": {
					"ruff": {"report": ruff_report},
					"secrets": {"report": secret_report},
					"builtin_secrets": {"report": builtin_report},
				},
			}

			def completed_document() -> dict[str, Any]:
				document = read(owned_directory(state_dir, root) / "latest.json")
				document.update(
					status="completed",
					wire=wire,
					report=None,
					engine_identity="current-engine",
				)
				write(owned_directory(state_dir, root) / "latest.json", document)
				return document

			failed_ruff = {**ruff_report, "reason": None, "selections": [], "inputs": []}
			failed_secrets = {
				**secret_report,
				"reason": None,
				"selections": [],
				"inputs": [
					{"path": "quality-gate.toml", "sha256": None},
					{"path": ".gitleaks.toml", "sha256": None},
					{"path": ".gitleaksignore", "sha256": None},
				],
			}
			first_reports: list[dict[str, Any]] | None = None
			with (
				patch("_shared.quality_background.launch"),
				patch("_shared.quality_background_validation.release_inventory", return_value={}),
				patch("_shared.quality_background_release.release_inventory", return_value={}),
				patch(
					"_shared.quality_background_validation.digest", return_value="current-engine"
				),
				patch("python_quality.check.validate_result", return_value=failed_ruff),
				patch("secret_scan.results.validate_result", return_value=failed_secrets),
			):
				for index in range(2):
					schedule(
						root,
						[
							{
								"path": source.name,
								"sha256": hashlib.sha256(content).hexdigest(),
							}
						],
						session=session,
						deadline=monotonic() + 5,
						checks=["ruff", "secrets"],
					)
					document = completed_document()
					reports = deliver(
						owned_directory(state_dir, root),
						document,
						identity(session.session_id),
						session,
						settings,
						monotonic() + 5,
					)
					if index == 0:
						first_reports = reports

		assert first_reports is not None
		self.assertEqual(
			[report["check"] for report in first_reports],
			["ruff", "secrets", "builtin_secrets"],
		)
		self.assertTrue(all(report["status"] == "failed" for report in first_reports))
		self.assertIsNone(reports, "Previously delivered findings must not be emitted again")

	def test_policy_release_hash_is_independent_from_interface_engine_hash(self) -> None:
		with tempfile.TemporaryDirectory() as temporary_directory:
			root = Path(temporary_directory)
			engine_identity = "a" * 64
			policy_identity = "b" * 64
			ruff_policy = "c" * 64
			ruff_wheel = "d" * 64
			ruff_native = "1" * 64
			secrets_tool = "e" * 64
			inventory: dict[str, Any] = {
				"sha256": policy_identity,
				"files": {
					"quality_gate/policy/ruff.toml": ruff_policy,
					"tools/ruff-0.16.4-py3-none-win_amd64.whl": ruff_wheel,
					"tools/gitleaks": secrets_tool,
				},
				"tools": [
					{
						"name": "ruff",
						"version": "0.16.4",
						"path": "tools/ruff-0.16.4-py3-none-win_amd64.whl",
						"sha256": ruff_wheel,
					},
					{
						"name": "gitleaks",
						"version": "8.30.1",
						"path": "tools/gitleaks",
						"sha256": secrets_tool,
					},
				],
			}
			selections: dict[str, dict[str, Any]] = {
				"ruff": {
					"policy_release": "v2.4.2",
					"release_sha256": policy_identity,
					"policy_sha256": ruff_policy,
					"ruff_version": "0.16.4",
					"ruff_sha256": ruff_native,
				},
				"secrets": {
					"policy_release": "v2.4.2",
					"release_sha256": policy_identity,
					"policy_source": "gitleaks-built-in",
					"policy_sha256": secrets_tool,
					"scanner_version": "8.30.1",
					"scanner_sha256": secrets_tool,
					"waiver_sha256": "f" * 64,
				},
			}
			for check, selection in selections.items():
				report = {"reason": None, "selections": [selection]}
				release_inventories = {
					"v3.2.0": {"sha256": engine_identity, "files": {}, "tools": []}
				}
				with patch(
					"_shared.quality_background_release.release_inventory", return_value=inventory
				):
					bound = _release_bound(
						report,
						{"root": str(root)},
						monotonic() + 5,
						check,
						release_inventories,
					)
				self.assertEqual(bound, report, check)
				self.assertNotEqual(engine_identity, selection["release_sha256"])
				tampered = {**selection, "release_sha256": "f" * 64}
				with patch(
					"_shared.quality_background_release.release_inventory", return_value=inventory
				):
					rejected = _release_bound(
						{"reason": None, "selections": [tampered]},
						{"root": str(root)},
						monotonic() + 5,
						check,
						{"v3.2.0": {"sha256": engine_identity, "files": {}, "tools": []}},
					)
				self.assertEqual(rejected["reason"], "release", check)

			self.assertNotEqual(ruff_wheel, selections["ruff"]["ruff_sha256"])
			corrupt_inventory = {
				**inventory,
				"files": {
					**inventory["files"],
					"tools/ruff-0.16.4-py3-none-win_amd64.whl": "f" * 64,
				},
			}
			with patch(
				"_shared.quality_background_release.release_inventory",
				return_value=corrupt_inventory,
			):
				rejected_wheel = _release_bound(
					{"reason": None, "selections": [selections["ruff"]]},
					{"root": str(root)},
					monotonic() + 5,
					"ruff",
					{"v3.2.0": {"sha256": engine_identity, "files": {}, "tools": []}},
				)
			self.assertEqual(rejected_wheel["reason"], "release")
