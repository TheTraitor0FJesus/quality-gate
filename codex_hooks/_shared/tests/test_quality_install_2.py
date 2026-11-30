from __future__ import annotations

from .quality_install_fixture import (
	BUNDLE,
	LEGACY,
	SOURCE,
	InstallError,
	Path,
	_ManagedRegistrationBase,
	_post_edit_group,
	activate,
	bundle_identity,
	install_engine_fixture,
	issue_temporary_directory,
	json,
	load_settings,
	native_launcher,
	patch,
	prepare,
	probe,
	rollback,
	settings_operation,
	subprocess,
	sys,
	tempfile,
	unittest,
)


class ManagedRegistration(_ManagedRegistrationBase):
	def test_bundle_identity_detects_diagnostic_source_change(self) -> None:
		with issue_temporary_directory() as root:
			for name in BUNDLE:
				path = root / name
				path.parent.mkdir(parents=True, exist_ok=True)
				path.write_bytes(b"original")
			before = bundle_identity(root)
			(root / "_shared/quality_diagnostics.py").write_bytes(b"changed")
			after = bundle_identity(root)
			self.assertNotEqual(
				before["_shared/quality_diagnostics.py"], after["_shared/quality_diagnostics.py"]
			)

	def test_encoded_windows_post_edit_registration_is_recognized(self) -> None:
		group = {
			"matcher": "apply_patch",
			"hooks": [
				{
					"command": (
						"python3 -B /checkout/codex_hooks/python_quality/post_edit_checks.py"
					),
					"commandWindows": (
						"powershell.exe -NoProfile -NonInteractive -EncodedCommand abc123"
					),
					"statusMessage": "Post-edit checks...",
					"timeout": 120,
				}
			],
		}
		self.assertEqual(_post_edit_group({"hooks": {"PostToolUse": [group]}}), (group, 0))

	def test_reinstallation_preserves_user_pause(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory)
			self.fixture(root)
			prepare(root)
			path = root / "hooks/_shared/python-quality-install.json"
			receipt = json.loads(path.read_bytes())
			receipt["paused"] = True
			path.write_text(json.dumps(receipt), encoding="utf-8")
			with (
				patch.dict(
					"os.environ",
					{"LOCALAPPDATA": str(root / "app-data"), "XDG_CACHE_HOME": str(root / "cache")},
				),
				patch("_shared.quality_background.cancel_all", return_value=[]),
			):
				rollback(root)
			prepare(root)
			self.assertTrue(json.loads(path.read_bytes())["paused"])
			with patch("_shared.quality_install_probe.probe", return_value=None):
				activate(root)
			self.assertTrue(json.loads(path.read_bytes())["paused"])

	def test_selected_integrity_reader_must_pass_probe_before_activation(self) -> None:
		settings = {
			"provider_release": "v3.2.0",
			"baseline_release": "v3.1.0",
			"budget_seconds": 10,
			"enabled": ["integrity"],
		}
		with (
			patch("python_quality.check.check_files") as check_ruff,
			patch("file_integrity.check.check_files", return_value={"status": "unchecked"}),
		):
			self.assertEqual(probe(settings), "integrity_probe_unchecked")
		check_ruff.assert_not_called()

	def test_integrity_probe_passes_without_ruff_runtime_or_enablement(self) -> None:
		settings = {
			"provider_release": "v3.2.0",
			"baseline_release": "v3.1.0",
			"budget_seconds": 10,
			"enabled": ["integrity"],
		}
		with (
			patch("python_quality.check.check_files") as check_ruff,
			patch("file_integrity.check.check_files", return_value={"status": "passed"}),
		):
			self.assertIsNone(probe(settings))
		check_ruff.assert_not_called()

	def test_integrity_activation_preserves_only_the_selected_mechanism(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory) / "host"
			self.fixture(root)
			prepare(root)
			settings = root / "hooks" / "_shared" / "python-quality.json"
			selection = {
				"baseline_release": "v3.1.0",
				"provider_release": "v3.2.0",
				"enabled": ["integrity"],
			}
			settings_operation(settings, "update", selection)
			with patch(
				"_shared.quality_install_probe.probe", return_value=None
			) as verify_selected_mechanisms:
				result = activate(root)
			self.assertEqual(load_settings(settings)["current"], selection)
		self.assertEqual(result["state"], "active")
		verify_selected_mechanisms.assert_called_once_with(selection, typing_probe_root=None)

	def test_probe_failure_keeps_registration_prepared(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory) / "host"
			_, wrapper = self.fixture(root)
			prepare(root)
			with patch(
				"_shared.quality_install_probe.probe",
				return_value="integrity_probe_unchecked",
			):
				with self.assertRaisesRegex(InstallError, "integrity_probe_unchecked"):
					activate(root)
			self.assertEqual(wrapper.read_bytes(), LEGACY)
			self.assertEqual(self.invoke(root, "status")[1]["state"], "prepared")

	@unittest.skipUnless(
		native_launcher().is_file(), "Machine-owned native release launcher is not installed"
	)
	def test_selected_secret_reader_must_pass_probe_before_activation(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory) / "host"
			_, wrapper = self.fixture(root)
			self.environment, _ = install_engine_fixture(root)
			self.assertEqual(self.invoke(root, "prepare")[0], 0)
			self.configure_runtime(root, 10)
			settings = root / "hooks" / "_shared" / "python-quality.json"
			settings_operation(
				settings, "update", {**load_settings(settings)["current"], "enabled": ["secrets"]}
			)
			code, result = self.invoke(root, "activate")
			self.assertEqual((code, result.get("reason")), (2, "secret_probe_unchecked"))
			self.assertEqual(wrapper.read_bytes(), LEGACY)
			self.assertEqual(self.invoke(root, "status")[1]["state"], "prepared")

	@unittest.skipUnless(
		native_launcher().is_file(), "Machine-owned native release launcher is not installed"
	)
	def test_secret_probe_activation_and_rollback_preserve_other_registrations(self) -> None:
		from secret_scan.tests.provider_fixture import install_secret_engine_fixture

		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory) / "host"
			original, wrapper = self.fixture(root)
			self.environment, _ = install_secret_engine_fixture(root)
			marker = Path(directory) / "secret-probe-ran"
			self.environment["SECRET_FIXTURE_MARKER"] = str(marker)
			self.assertEqual(self.invoke(root, "prepare")[0], 0)
			self.configure_runtime(root, 10)
			settings = root / "hooks" / "_shared" / "python-quality.json"
			settings_operation(
				settings, "update", {**load_settings(settings)["current"], "enabled": ["secrets"]}
			)
			self.assertEqual(self.invoke(root, "activate")[0], 0)
			self.assertTrue(marker.exists(), "Selected secret provider was never verified")
			self.assertEqual(load_settings(settings)["current"]["enabled"], ["secrets"])
			self.assertEqual(self.invoke(root, "rollback")[0], 0)
			self.assertEqual(load_settings(settings)["current"]["enabled"], [])
			self.assertEqual(wrapper.read_bytes(), LEGACY)
			self.assertEqual(json.loads((root / "hooks.json").read_bytes()), original)

	def test_activation_without_prerequisites_preserves_the_legacy_route(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory)
			_, wrapper = self.fixture(root)
			self.assertEqual(self.invoke(root, "prepare")[0], 0)
			before = (root / "hooks.json").read_bytes()
			code, result = self.invoke(root, "activate")
			self.assertEqual(code, 2)
			self.assertEqual(result["reason"], "activation_prerequisites_missing")
			self.assertEqual(wrapper.read_bytes(), LEGACY)
			self.assertEqual((root / "hooks.json").read_bytes(), before)

	def test_shell_timeout_allows_work_cleanup_and_startup(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory)
			self.fixture(root)
			self.assertEqual(self.invoke(root, "prepare")[0], 0)
			configuration = json.loads((root / "hooks.json").read_bytes())
			for event in ("PreToolUse", "PostToolUse"):
				owned = next(
					item for item in configuration["hooks"][event] if item["matcher"] == "^Bash$"
				)
				# Ten seconds of work, three for cleanup, two for startup/delivery.
				self.assertGreaterEqual(owned["hooks"][0]["timeout"], 15)

	@unittest.skipUnless(
		native_launcher().is_file(), "Machine-owned native release launcher is not installed"
	)
	def test_activation_default_allows_work_beyond_the_latency_target(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory) / "host"
			self.fixture(root)
			self.assertEqual(self.invoke(root, "prepare")[0], 0)
			self.configure_runtime(root, budget=None)
			self.environment, _ = install_engine_fixture(root)
			self.environment["FIXTURE_MIN_REMAINING_MS"] = "2500"
			code, result = self.invoke(root, "activate")
			self.assertEqual(code, 0, result)
			self.assertEqual(result["state"], "active")

	@unittest.skipUnless(
		native_launcher().is_file(), "Machine-owned native release launcher is not installed"
	)
	def test_verified_provider_activation_disable_and_rollback_are_reversible(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory) / "host"
			_, wrapper = self.fixture(root)
			self.assertEqual(self.invoke(root, "prepare")[0], 0)
			self.configure_runtime(root)
			self.environment, _ = install_engine_fixture(root)
			code, result = self.invoke(root, "activate")
			self.assertEqual(code, 0, result)
			self.assertEqual(result["state"], "active")
			self.assertTrue(result["live_acceptance_required"])
			self.assertEqual(wrapper.read_bytes(), LEGACY)
			settings = json.loads((root / "hooks" / "_shared" / "python-quality.json").read_bytes())
			self.assertEqual(settings["current"]["enabled"], ["ruff"])
			disabled = {**settings["current"], "enabled": []}
			changed = subprocess.run(
				[
					sys.executable,
					"-B",
					str(SOURCE / "_shared" / "quality_settings.py"),
					"--file",
					str(root / "hooks" / "_shared" / "python-quality.json"),
					"update",
				],
				input=json.dumps(disabled),
				capture_output=True,
				text=True,
				encoding="utf-8",
				timeout=5,
			)
			self.assertEqual(changed.returncode, 0, changed.stdout)
			if (native_launcher().parent / "codex_hook_adapter.py").is_file():
				project = root.parent / "project"
				project.mkdir()
				token = "sk-" + "a" * 30
				(project / "a.py").write_text(f'token = "{token}"\n', encoding="utf-8")
				calls = Path(self.environment["FIXTURE_PROVIDER_CALLS"])
				before_calls = calls.read_bytes()
				event = {
					"hook_event_name": "PostToolUse",
					"tool_name": "apply_patch",
					"cwd": str(project),
					"tool_input": {
						"command": "*** Begin Patch\n*** Add File: a.py\n+fixture\n*** End Patch"
					},
					"tool_response": "Success. Updated the following files:\nA a.py\n",
				}
				protected = subprocess.run(
					[sys.executable, "-B", str(SOURCE / "python_quality" / "post_edit_checks.py")],
					input=json.dumps(event),
					capture_output=True,
					text=True,
					encoding="utf-8",
					env=self.environment,
					timeout=5,
				)
				self.assertEqual(protected.returncode, 0, protected.stderr)
				self.assertEqual(json.loads(protected.stdout)["decision"], "block")
				self.assertFalse(
					token in protected.stdout + protected.stderr,
					"Synthetic secret was exposed by installed-route output",
				)
				self.assertEqual(calls.read_bytes(), before_calls)
			code, result = self.invoke(root, "rollback")
			self.assertEqual(code, 0, result)
			self.assertEqual(wrapper.read_bytes(), LEGACY)
			settings = json.loads((root / "hooks" / "_shared" / "python-quality.json").read_bytes())
			self.assertEqual(settings["current"]["enabled"], [])

	@unittest.skipUnless(
		native_launcher().is_file(), "Machine-owned native release launcher is not installed"
	)
	def test_corrupt_engine_cannot_activate_or_replace_legacy_protection(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory) / "host"
			_, wrapper = self.fixture(root)
			self.assertEqual(self.invoke(root, "prepare")[0], 0)
			self.configure_runtime(root)
			self.environment, wheel = install_engine_fixture(root)
			wheel.write_bytes(b"corrupt")
			code, result = self.invoke(root, "activate")
			self.assertEqual(code, 2)
			self.assertEqual(result["reason"], "provider_probe_unchecked")
			self.assertEqual(wrapper.read_bytes(), LEGACY)

	def test_prepare_appends_handlers_without_replacing_legacy_or_trust(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory)
			original, wrapper = self.fixture(root)
			trust = root / "config.toml"
			trust.write_bytes(b"# existing trust state\n")
			code, result = self.invoke(root, "prepare")
			self.assertEqual(code, 0)
			self.assertEqual(result["state"], "prepared")
			updated = json.loads((root / "hooks.json").read_bytes())
			self.assertEqual(updated["hooks"]["PreToolUse"][:-1], original["hooks"]["PreToolUse"])
			self.assertEqual(updated["hooks"]["PostToolUse"][:-1], original["hooks"]["PostToolUse"])
			self.assertEqual(updated["hooks"]["Stop"][:-1], original["hooks"]["Stop"])
			self.assertEqual(updated["hooks"]["Interrupt"][0]["hooks"][0]["timeout"], 3)
			self.assertEqual(wrapper.read_bytes(), LEGACY)
			self.assertEqual(trust.read_bytes(), b"# existing trust state\n")

	def test_prepare_is_idempotent(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory)
			self.fixture(root)
			self.assertEqual(self.invoke(root, "prepare")[0], 0)
			before = (root / "hooks.json").read_bytes()
			self.assertEqual(self.invoke(root, "prepare")[0], 0)
			self.assertEqual((root / "hooks.json").read_bytes(), before)

	def test_rollback_preserves_registrations_added_after_prepare(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory)
			original, wrapper = self.fixture(root)
			self.assertEqual(self.invoke(root, "prepare")[0], 0)
			configuration = json.loads((root / "hooks.json").read_bytes())
			later = {"matcher": "*", "hooks": [{"type": "command", "command": "later-user-hook"}]}
			configuration["hooks"]["PostToolUse"].append(later)
			(root / "hooks.json").write_text(json.dumps(configuration), encoding="utf-8")
			code, result = self.invoke(root, "rollback")
			self.assertEqual(code, 0, result)
			self.assertEqual(result["state"], "rolled_back")
			updated = json.loads((root / "hooks.json").read_bytes())
			self.assertEqual(
				updated["hooks"]["PostToolUse"], original["hooks"]["PostToolUse"] + [later]
			)
			self.assertEqual(wrapper.read_bytes(), LEGACY)
			self.assertEqual(self.invoke(root, "prepare")[0], 0)
