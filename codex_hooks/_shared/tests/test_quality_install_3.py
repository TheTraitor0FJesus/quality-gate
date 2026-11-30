from __future__ import annotations

from .quality_install_fixture import (
	Path,
	_ManagedRegistrationBase,
	issue_temporary_directory,
	json,
	patch,
	post_edit_registration,
	run_locked_updates,
	tempfile,
	write_configuration,
)


class ManagedRegistration2(_ManagedRegistrationBase):
	def test_custom_legacy_wrapper_is_never_overwritten(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory)
			_, wrapper = self.fixture(root)
			wrapper.write_bytes(b"# custom unmanaged wrapper\n")
			code, result = self.invoke(root, "prepare")
			self.assertEqual(code, 0, result)
			self.assertEqual(result["state"], "prepared")
			self.assertEqual(wrapper.read_bytes(), b"# custom unmanaged wrapper\n")

	def test_rollback_rejects_an_edited_managed_registration(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory)
			self.fixture(root)
			self.assertEqual(self.invoke(root, "prepare")[0], 0)
			configuration = json.loads((root / "hooks.json").read_bytes())
			configuration["hooks"]["PostToolUse"][-1]["hooks"][0]["command"] = "user-edited-command"
			(root / "hooks.json").write_text(json.dumps(configuration), encoding="utf-8")
			before = (root / "hooks.json").read_bytes()
			code, result = self.invoke(root, "rollback")
			self.assertEqual(code, 2)
			self.assertEqual(result["reason"], "registration_conflict")
			self.assertEqual((root / "hooks.json").read_bytes(), before)

	def test_rollback_and_post_edit_install_share_a_bounded_lock(self) -> None:
		with issue_temporary_directory() as temporary:
			root = temporary / "host"
			original, _ = self.fixture(root)
			self.assertEqual(self.invoke(root, "prepare")[0], 0)
			ready_dir = temporary / "ready"
			ready_dir.mkdir()
			release = temporary / "release"
			workers = (
				(
					"rollback",
					"_shared.quality_install",
					["quality-install", "--root", str(root), "rollback"],
				),
				(
					"install",
					"python_quality.install_post_edit_hook",
					[
						"install-post-edit-hook",
						"install",
						"--root",
						str(root),
					],
				),
			)
			results = run_locked_updates(self, root, workers, ready_dir, release, self.environment)

			rollback_result = json.loads(results["rollback"])
			self.assertEqual(rollback_result["state"], "rolled_back")
			configuration = json.loads((root / "hooks.json").read_text(encoding="utf-8"))
			self.assertEqual(configuration["hooks"]["PreToolUse"], original["hooks"]["PreToolUse"])
			self.assertEqual(configuration["hooks"]["Stop"], original["hooks"]["Stop"])
			self.assertIn(
				post_edit_registration(root),
				configuration["hooks"]["PostToolUse"],
			)
			receipt = json.loads(
				(root / "hooks" / "_shared" / "python-quality-install.json").read_text(
					encoding="utf-8"
				)
			)
			self.assertEqual(receipt["state"], "rolled_back")
			self.assertTrue(
				all(
					group not in configuration["hooks"].get(event, [])
					for event, group in receipt["groups"].items()
				)
			)

	def test_failed_hooks_json_replace_keeps_existing_file_valid(self) -> None:
		with issue_temporary_directory() as root:
			original = {
				"description": "preserve this",
				"hooks": {"PreToolUse": [{"matcher": "*", "hooks": []}]},
			}
			path = root / "hooks.json"
			path.write_text(json.dumps(original, indent=2), encoding="utf-8")
			before = path.read_bytes()
			updated = {**original, "hooks": {"PostToolUse": [{"matcher": "apply_patch"}]}}
			with (
				patch(
					"_shared.hook_registration.os.replace",
					side_effect=OSError("replace denied"),
				),
				self.assertRaisesRegex(OSError, "replace denied"),
			):
				write_configuration(root, updated)
			self.assertEqual(path.read_bytes(), before)
			self.assertEqual(json.loads(path.read_text(encoding="utf-8")), original)
			self.assertEqual(list(root.glob("tmp*")), [])
