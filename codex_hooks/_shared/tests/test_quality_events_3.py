from __future__ import annotations

from .quality_events_fixture import (
	Path,
	_PatchEventsBase,
	hashlib,
	os,
	subprocess,
	tempfile,
	unittest,
)


class PatchEvents(_PatchEventsBase):
	def test_codex_execution_envelope_preserves_patch_confirmation(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory)
			(root / ".git").mkdir()
			(root / "a.py").write_bytes(b"VALUE = 1\n")
			command = "*** Begin Patch\n*** Add File: a.py\n+VALUE = 1\n*** End Patch"
			for newline in ("\n", "\r\n"):
				with self.subTest(newline=newline):
					response = newline.join(
						[
							"Exit code: 0",
							"Wall time: 0 seconds",
							"Output:",
							"Success. Updated the following files:",
							"A a.py",
							"",
						]
					)
					result = self.invoke(root, command, response)
					self.assertEqual(result["status"], "attributed", result)
					self.assertEqual(result["files"][0]["path"], "a.py")

	def test_failed_or_unrecognized_envelope_cannot_confirm_a_patch(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory)
			(root / "a.py").write_bytes(b"VALUE = 1\n")
			body = "Success. Updated the following files:\nA a.py\n"
			for header in (
				"Exit code: 1\nWall time: 0 seconds\nOutput:\n",
				"noise\nExit code: 0\nWall time: 0 seconds\nOutput:\n",
				"Exit code: unknown\nWall time: 0 seconds\nOutput:\n",
				"Exit code: 0\nOutput:\n",
			):
				with self.subTest(header=header):
					result = self.invoke(
						root,
						"*** Begin Patch\n*** Add File: a.py\n+VALUE = 1\n*** End Patch",
						header + body,
					)
					self.assertEqual(result["status"], "unchecked", result)
					self.assertEqual(result["reason"], "mutation_not_confirmed")
					self.assertEqual(result["files"], [])

	def test_multifile_patch_reports_final_content_and_rename_destination(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory)
			(root / ".git").mkdir()
			(root / "space ü.py").write_bytes(b"value = 1\n")
			(root / "renamed.py").write_text("value = 2\n", encoding="utf-8")
			patch = "\n".join(
				[
					"*** Begin Patch",
					"*** Add File: space ü.py",
					"+value = 1",
					"*** Update File: old.py",
					"*** Move to: renamed.py",
					"@@",
					"-value = 0",
					"+value = 2",
					"*** Delete File: gone.py",
					"*** End Patch",
				]
			)
			response = (
				"Success. Updated the following files:\nA space ü.py\nM renamed.py\nD gone.py\n"
			)
			result = self.invoke(root, patch, response)
			self.assertEqual(result["status"], "attributed")
			self.assertEqual(result["schema"], 1)
			self.assertEqual(
				[(item["path"], item["operation"]) for item in result["files"]],
				[("space ü.py", "added"), ("renamed.py", "renamed"), ("gone.py", "deleted")],
			)
			self.assertEqual(
				result["files"][0]["sha256"], hashlib.sha256(b"value = 1\n").hexdigest()
			)
			self.assertIsNone(result["files"][2]["sha256"])

	def test_failed_patch_is_not_a_successful_edit(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			result = self.invoke(
				Path(directory),
				"*** Begin Patch\n*** Add File: a.py\n+x=1\n*** End Patch",
				"Failed to apply patch",
			)
			self.assertEqual(result["status"], "unchecked")
			self.assertEqual(result["files"], [])
			self.assertEqual(result["reason"], "mutation_not_confirmed")

	def test_success_header_cannot_attribute_an_unlisted_existing_file(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory)
			(root / "unrelated.py").write_text("keep = 1\n", encoding="utf-8")
			result = self.invoke(
				root,
				"*** Begin Patch\n"
				"*** Update File: unrelated.py\n"
				"@@\n-keep = 0\n+keep = 1\n*** End Patch",
				"Success. Updated the following files:\nM other.py\n",
			)
			self.assertEqual(result["status"], "unchecked")
			self.assertEqual(result["files"], [])
			self.assertEqual(result["reason"], "mutation_not_confirmed")

	def test_relative_escape_is_unchecked(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory)
			(root / "project").mkdir()
			(root / "project/.git").mkdir()
			(root / "outside.py").write_text("keep = 1\n", encoding="utf-8")
			result = self.invoke(
				root / "project",
				"*** Begin Patch\n"
				"*** Update File: ../outside.py\n"
				"@@\n-keep = 0\n+keep = 1\n*** End Patch",
				"Success. Updated the following files:\nM ../outside.py\n",
			)
			self.assertEqual(result["status"], "unchecked")
			self.assertEqual(result["reason"], "unsafe_path")

	def test_absolute_path_outside_cwd_is_supported(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory)
			(root / ".git").mkdir()
			(root / "nested").mkdir()
			path = root / "absolute.py"
			path.write_text("value = 1\n", encoding="utf-8")
			result = self.invoke(
				root / "nested",
				f"*** Begin Patch\n*** Add File: {path}\n+value = 1\n*** End Patch",
				f"Success. Updated the following files:\nA {path}\n",
			)
			self.assertEqual(result["status"], "attributed")
			self.assertEqual(result["files"][0]["path"], "absolute.py")

	def test_file_count_limit_rejects_the_whole_batch(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory)
			sections = []
			responses = []
			for index in range(11):
				name = f"file{index}.py"
				(root / name).write_text("value = 1\n", encoding="utf-8")
				sections.append(f"*** Add File: {name}\n+value = 1")
				responses.append(f"A {name}")
			result = self.invoke(
				root,
				"*** Begin Patch\n" + "\n".join(sections) + "\n*** End Patch",
				"Success. Updated the following files:\n" + "\n".join(responses),
			)
			self.assertEqual(result["status"], "unchecked")
			self.assertEqual(result["reason"], "file_count_limit")
			self.assertEqual(result["files"], [])

	def test_oversized_file_is_unchecked(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory)
			(root / "large.py").write_bytes(b"x" * (128 * 1024 + 1))
			result = self.invoke(
				root,
				"*** Begin Patch\n*** Add File: large.py\n+x\n*** End Patch",
				"Success. Updated the following files:\nA large.py\n",
			)
			self.assertEqual(result["status"], "unchecked")
			self.assertEqual(result["reason"], "file_size_limit")
			self.assertEqual(result["files"], [])

	def test_nested_workdir_uses_project_relative_paths(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory)
			(root / ".git").mkdir()
			(root / "nested").mkdir()
			(root / "nested/a.py").write_text("value = 1\n", encoding="utf-8")
			result = self.invoke(
				root / "nested",
				"*** Begin Patch\n*** Add File: a.py\n+value = 1\n*** End Patch",
				"Success. Updated the following files:\nA a.py\n",
			)
			self.assertEqual(result["status"], "attributed")
			self.assertEqual(result["files"][0]["path"], "nested/a.py")
			self.assertEqual(Path(result["files"][0]["root"]), root.resolve())

	def test_deleted_target_is_never_read(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			result = self.invoke(
				Path(directory),
				"*** Begin Patch\n*** Delete File: gone.py\n*** End Patch",
				"Success. Updated the following files:\nD gone.py\n",
			)
			self.assertEqual(result["status"], "attributed")
			self.assertEqual(result["files"][0]["operation"], "deleted")
			self.assertIsNone(result["files"][0]["sha256"])

	def test_symlink_target_is_unchecked_without_reading_external_content(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory)
			(root / "original.py").write_text("private = 1\n", encoding="utf-8")
			try:
				(root / "linked.py").symlink_to(root / "original.py")
			except OSError:
				self.skipTest("OS account cannot create symbolic links")
			result = self.invoke(
				root,
				"*** Begin Patch\n"
				"*** Update File: linked.py\n"
				"@@\n-private = 0\n+private = 1\n*** End Patch",
				"Success. Updated the following files:\nM linked.py\n",
			)
			self.assertEqual(result["status"], "unchecked")
			self.assertEqual(result["files"], [])
			self.assertEqual(result["reason"], "unsafe_path")

	@unittest.skipUnless(os.name == "nt", "Windows junction boundary")
	def test_windows_junction_cannot_redirect_a_patch_to_external_content(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			root, external = base / "project", base / "external"
			root.mkdir()
			external.mkdir()
			(external / "keep.py").write_bytes(b"value = 1\n")
			link = root / "linked"
			created = subprocess.run(
				["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(external)],
				capture_output=True,
				text=True,
				encoding="utf-8",
				errors="replace",
				timeout=5,
			)
			self.assertEqual(created.returncode, 0, created.stderr)
			try:
				result = self.invoke(
					root,
					"*** Begin Patch\n"
					"*** Update File: linked/keep.py\n"
					"@@\n-value = 0\n+value = 1\n*** End Patch",
					"Success. Updated the following files:\nM linked/keep.py\n",
				)
				self.assertEqual(result["status"], "unchecked")
				self.assertEqual(result["reason"], "unsafe_path")
				self.assertEqual(result["files"], [])
				self.assertEqual((external / "keep.py").read_bytes(), b"value = 1\n")
			finally:
				link.rmdir()
