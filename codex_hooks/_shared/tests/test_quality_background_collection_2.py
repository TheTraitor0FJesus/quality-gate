from __future__ import annotations

from .quality_background_collection_fixture import (
	Any,
	BackgroundSession,
	Path,
	_BackgroundCollectionBase,
	_finding_signature,
	_validate_ruff,
	_validate_secrets,
	_visible_reports,
	file_signatures,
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
)


class BackgroundCollection2(_BackgroundCollectionBase):
	def test_secret_signature_ignores_new_clean_files(self) -> None:
		finding = {
			"check_id": "secrets.candidate",
			"line": 1,
			"fingerprint": "a" * 64,
			"status": "failed",
		}
		original = {
			"check": "secrets",
			"status": "failed",
			"files": [{"path": "example.py", "findings": [finding]}],
		}
		with_clean_file = {
			**original,
			"files": [
				*original["files"],
				{"path": "clean.py", "findings": []},
			],
		}
		self.assertNotEqual(
			_finding_signature("secrets", original),
			_finding_signature("secrets", with_clean_file),
		)
		document = {
			"checks": ["secrets"],
			"request": {"event_id": "same-secret-finding"},
			"last_findings": {"audience": {"secrets": _finding_signature("secrets", original)}},
		}
		with patch("_shared.quality_background.acknowledge", return_value=True):
			delivery = _visible_reports([with_clean_file], document, Path("."), "audience", False)
		self.assertIsNone(delivery)

	def test_reader_deduplication_retains_findings_for_unobserved_paths(self) -> None:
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
			root = base / "project"
			root.mkdir()
			a_path = root / "a.py"
			b_path = root / "b.py"
			a_bytes = b"A: int = 1\n"
			b_bytes = b"B: int = 2\n"
			a_path.write_bytes(a_bytes)
			b_path.write_bytes(b_bytes)
			session = BackgroundSession(settings_path, state_dir, "path-scoped-findings")
			audience = identity(session.session_id)
			ruff_finding = {"check_id": "ruff", "rule": "F821", "line": 1, "column": 1}
			secret_finding = {
				"check_id": "secrets.candidate",
				"line": 1,
				"fingerprint": "a" * 64,
				"status": "failed",
			}
			builtin_finding = {"path": "a.py", "line": 1, "check_id": "secrets.builtin"}
			a_reports: list[dict[str, Any]] = [
				{
					"check": "ruff",
					"status": "failed",
					"files": [
						{
							"path": "a.py",
							"status": "failed",
							"format": "passed",
							"findings": [ruff_finding],
						}
					],
				},
				{
					"check": "secrets",
					"status": "failed",
					"files": [{"path": "a.py", "findings": [secret_finding]}],
				},
				{
					"check": "builtin_secrets",
					"status": "failed",
					"files": [builtin_finding],
				},
			]
			clean_reports: list[dict[str, Any]] = [
				{"check": "ruff", "status": "passed", "files": [{"path": "b.py"}]},
				{"check": "secrets", "status": "passed", "files": [{"path": "b.py"}]},
				{"check": "builtin_secrets", "status": "passed", "files": []},
			]
			with patch("_shared.quality_background.launch"):
				for index, (path, content, reports) in enumerate(
					(
						(a_path, a_bytes, a_reports),
						(b_path, b_bytes, clean_reports),
						(a_path, a_bytes, a_reports),
					)
				):
					schedule(
						root,
						[
							{
								"path": path.name,
								"sha256": hashlib.sha256(content).hexdigest(),
							}
						],
						session=session,
						deadline=monotonic() + 5,
						checks=["ruff", "secrets"],
					)
					directory = owned_directory(state_dir, root)
					document = read(directory / "latest.json")
					visible = _visible_reports(reports, document, directory, audience, False)
					if index > 0:
						self.assertIsNone(visible)
					else:
						self.assertEqual(len(visible or []), 3)
			self.assertEqual(
				read(directory / "latest.json")["last_findings"][audience],
				{
					"ruff": {"a.py": file_signatures("ruff", a_reports[0])["a.py"]},
					"secrets": {"a.py": file_signatures("secrets", a_reports[1])["a.py"]},
					"builtin_secrets": {
						"a.py": file_signatures("builtin_secrets", a_reports[2])["a.py"]
					},
				},
			)

	def test_partial_reader_findings_emit_only_new_actionable_items(self) -> None:
		ruff_first = {"check_id": "ruff", "rule": "F401", "line": 1, "column": 1}
		ruff_remaining = {"check_id": "ruff", "rule": "F821", "line": 2, "column": 1}
		ruff_new = {"check_id": "ruff", "rule": "F841", "line": 3, "column": 1}
		secret_first = {
			"check_id": "secrets.candidate",
			"path": "example.py",
			"target": "example.py:1",
			"line": 1,
			"fingerprint": "a" * 64,
			"status": "failed",
		}
		secret_remaining = {
			**secret_first,
			"line": 2,
			"target": "example.py:2",
			"fingerprint": "b" * 64,
		}
		secret_new = {**secret_first, "line": 3, "target": "example.py:3", "fingerprint": "c" * 64}
		builtin_first = {"path": "example.py", "line": 4, "check_id": "secrets.builtin"}
		builtin_remaining = {"path": "example.py", "line": 5, "check_id": "secrets.builtin"}
		builtin_new = {"path": "example.py", "line": 6, "check_id": "secrets.builtin"}
		previous_reports: list[dict[str, Any]] = [
			{
				"check": "ruff",
				"status": "failed",
				"files": [
					{
						"path": "example.py",
						"status": "failed",
						"format": "passed",
						"findings": [ruff_first, ruff_remaining],
					}
				],
			},
			{
				"check": "secrets",
				"status": "failed",
				"files": [
					{
						"path": "example.py",
						"findings": [secret_first, secret_remaining],
					}
				],
			},
			{
				"check": "builtin_secrets",
				"status": "failed",
				"files": [builtin_first, builtin_remaining],
			},
		]
		remaining_reports = [
			{
				**previous_reports[0],
				"files": [{**previous_reports[0]["files"][0], "findings": [ruff_remaining]}],
			},
			{
				**previous_reports[1],
				"files": [{"path": "example.py", "findings": [secret_remaining]}],
			},
			{**previous_reports[2], "files": [builtin_remaining]},
		]
		current_reports = [
			{
				**remaining_reports[0],
				"files": [
					{**remaining_reports[0]["files"][0], "findings": [ruff_remaining, ruff_new]}
				],
			},
			{
				**remaining_reports[1],
				"files": [{"path": "example.py", "findings": [secret_remaining, secret_new]}],
			},
			{**remaining_reports[2], "files": [builtin_remaining, builtin_new]},
		]
		document = {
			"checks": ["ruff", "secrets"],
			"request": {"event_id": "partial-findings"},
			"last_findings": {
				"audience": {
					report["check"]: _finding_signature(report["check"], report)
					for report in previous_reports
				}
			},
		}

		with patch("_shared.quality_background.acknowledge", return_value=True):
			unchanged = _visible_reports(remaining_reports, document, Path("."), "audience", False)
			delivered = _visible_reports(current_reports, document, Path("."), "audience", False)

		self.assertIsNone(unchanged)
		assert delivered is not None
		self.assertEqual(delivered[0]["files"][0]["findings"], [ruff_new])
		self.assertEqual(delivered[1]["files"][0]["findings"], [secret_new])
		self.assertEqual(delivered[2]["files"], [builtin_new])

	def test_not_applicable_readers_recheck_restored_deleted_inputs(self) -> None:
		with tempfile.TemporaryDirectory() as temporary_directory:
			root = Path(temporary_directory)
			request = {
				"root": str(root.resolve()),
				"files": [{"path": "removed.py", "sha256": None}],
			}
			deadline = monotonic() + 5
			ruff_report = {
				"schema": 1,
				"status": "not_applicable",
				"reason": "no_python_files",
				"files": [],
				"phase": "validate",
				"writes_may_have_occurred": False,
			}
			secret_report = {
				"schema": 1,
				"check": "secrets",
				"check_id": "secrets.candidate",
				"status": "not_applicable",
				"reason": "no_files",
				"files": [],
				"selections": [],
				"inputs": [],
				"writes_may_have_occurred": False,
			}
			settings = {"provider_release": "v3.2.0", "baseline_release": "v2.4.2"}
			self.assertEqual(
				_validate_ruff(ruff_report, request, settings, deadline, {})["status"],
				"not_applicable",
			)
			self.assertEqual(
				_validate_secrets(secret_report, request, settings, deadline, {})["status"],
				"not_applicable",
			)
			(root / "removed.py").write_text("TOKEN = 1\n", encoding="utf-8")
			stale_ruff = _validate_ruff(ruff_report, request, settings, deadline, {})
			stale_secrets = _validate_secrets(secret_report, request, settings, deadline, {})

		self.assertEqual(
			stale_ruff, {"check": "ruff", "status": "unchecked", "reason": "stale_result"}
		)
		self.assertEqual(
			stale_secrets,
			{"check": "secrets", "status": "unchecked", "reason": "stale_result"},
		)

	def test_mixed_reader_requests_reject_restored_deleted_inputs(self) -> None:
		for check in ("ruff", "secrets"):
			with self.subTest(check=check), tempfile.TemporaryDirectory() as temporary_directory:
				root = Path(temporary_directory)
				existing = root / "existing.py"
				existing_bytes = b"VALUE: int = 1\n"
				existing.write_bytes(existing_bytes)
				request = {
					"root": str(root.resolve()),
					"files": [
						{
							"path": "existing.py",
							"sha256": hashlib.sha256(existing_bytes).hexdigest(),
						},
						{"path": "removed.py", "sha256": None},
					],
				}
				removed = root / "removed.py"
				removed.write_bytes(b"RESTORED: int = 2\n")
				provider = (
					{
						"schema": 1,
						"status": "failed",
						"files": [],
					}
					if check == "ruff"
					else {
						"schema": 1,
						"check": "secrets",
						"check_id": "secrets.candidate",
						"status": "failed",
						"files": [],
						"selections": [],
					}
				)
				validated: dict[str, Any] = {
					"check": check,
					"status": "failed",
					"reason": None,
					"files": [],
					"selections": [],
				}
				validator_path = (
					"python_quality.check.validate_result"
					if check == "ruff"
					else "secret_scan.results.validate_result"
				)
				with patch(validator_path, return_value=validated) as validator:
					if check == "ruff":
						result = _validate_ruff(
							provider,
							request,
							{"provider_release": "v3.2.0"},
							monotonic() + 5,
							{},
						)
					else:
						result = _validate_secrets(
							provider,
							request,
							{"provider_release": "v3.2.0", "baseline_release": "v2.4.2"},
							monotonic() + 5,
							{},
						)
				self.assertEqual(
					result,
					{"check": check, "status": "unchecked", "reason": "stale_result"},
				)
				self.assertEqual(
					validator.call_args.args[2]["files"],
					[request["files"][0]],
				)

	def test_reader_configuration_inputs_are_rechecked_after_release_binding(self) -> None:
		for check in ("ruff", "secrets"):
			with self.subTest(check=check), tempfile.TemporaryDirectory() as temporary_directory:
				root = Path(temporary_directory)
				source = root / "example.py"
				source_bytes = b"VALUE: int = 1\n"
				source.write_bytes(source_bytes)
				request = {
					"root": str(root.resolve()),
					"files": [
						{
							"path": source.name,
							"sha256": hashlib.sha256(source_bytes).hexdigest(),
						}
					],
				}
				config = root / (".ruff.toml" if check == "ruff" else "quality-gate.toml")
				original = b"ORIGINAL CONFIG\n"
				config.write_bytes(original)
				if check == "ruff":
					inputs: list[dict[str, Any]] = [
						{
							"path": config.name,
							"sha256": hashlib.sha256(original).hexdigest(),
						}
					]
					provider = {"schema": 1, "status": "failed", "files": []}
					settings = {"provider_release": "v3.2.0"}
					validator_path = "python_quality.check.validate_result"
				else:
					inputs = [
						{
							"path": "quality-gate.toml",
							"sha256": hashlib.sha256(original).hexdigest(),
						},
						{"path": ".gitleaks.toml", "sha256": None},
						{"path": ".gitleaksignore", "sha256": None},
					]
					provider = {
						"schema": 1,
						"check": "secrets",
						"check_id": "secrets.candidate",
						"status": "failed",
						"files": [],
						"selections": [],
					}
					settings = {"provider_release": "v3.2.0", "baseline_release": "v2.4.2"}
					validator_path = "secret_scan.results.validate_result"
				validated: dict[str, Any] = {
					"check": check,
					"status": "failed",
					"reason": None,
					"files": [],
					"selections": [],
					"inputs": inputs,
				}

				def change_config_after_release(
					report: dict[str, Any], *_args: object, config_path: Path = config
				) -> dict[str, Any]:
					config_path.write_bytes(b"CHANGED CONFIG\n")
					return report

				with (
					patch(validator_path, return_value=validated),
					patch(
						"_shared.quality_background_validation._release_bound",
						side_effect=change_config_after_release,
					),
				):
					if check == "ruff":
						result = _validate_ruff(provider, request, settings, monotonic() + 5, {})
					else:
						result = _validate_secrets(provider, request, settings, monotonic() + 5, {})
				self.assertEqual(
					result,
					{"check": check, "status": "unchecked", "reason": "stale_result"},
				)
