from __future__ import annotations

from .quality_feedback_fixture import (
	Any,
	Path,
	_ModelFeedbackBase,
	deepcopy,
	feedback,
	json,
	quality_feedback,
	tempfile,
)


class ModelFeedback(_ModelFeedbackBase):
	def test_repeated_fresh_findings_keep_status_and_retain_full_source_free_report(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			reports, arguments = self.delivery_fixture(base)
			first = quality_feedback.deliver_feedback("PostToolUse", reports, **arguments)
			repeated = quality_feedback.deliver_feedback("PostToolUse", reports, **arguments)
			assert first is not None and repeated is not None
			self.assertIn("a.py:80:89", first["hookSpecificOutput"]["additionalContext"])
			context = repeated["hookSpecificOutput"]["additionalContext"]
			self.assertIn("Ruff FAILED", context)
			self.assertIn("unchanged", context)
			self.assertIn("verification repeated", context)
			self.assertIn("a.py:7:8", context)
			self.assertNotIn("a.py:80:89", context)
			evidence = list((base / "evidence").glob("*.json"))
			self.assertEqual(len(evidence), 1)
			retained = evidence[0].read_text(encoding="utf-8")
			self.assertIn("a.py:80:89", retained)
			self.assertNotIn("synthetic-private-fragment", json.dumps(repeated) + retained)

	def test_changed_provenance_and_sessions_restore_complete_feedback(self) -> None:
		cases = (
			("content", ("files", 0, "sha256"), "d" * 64),
			("engine", ("engine_version",), "2.6.2"),
			("runtime", ("selections", 0, "runtime_fingerprint"), "d" * 64),
			("policy", ("selections", 0, "policy_release"), "v2.5.0"),
			("tool", ("selections", 0, "ruff_sha256"), "d" * 64),
			("configuration", ("inputs", 0, "sha256"), "d" * 64),
		)
		for name, location, value in cases:
			with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
				reports, arguments = self.delivery_fixture(Path(directory))
				quality_feedback.deliver_feedback("PostToolUse", reports, **arguments)
				changed = deepcopy(reports)
				target: Any = changed[0]
				for part in location[:-1]:
					target = target[part]
				target[location[-1]] = value
				result = quality_feedback.deliver_feedback("PostToolUse", changed, **arguments)
				assert result is not None
				self.assertIn("a.py:80:89", result["hookSpecificOutput"]["additionalContext"])
		with tempfile.TemporaryDirectory() as directory:
			reports, arguments = self.delivery_fixture(Path(directory))
			quality_feedback.deliver_feedback("PostToolUse", reports, **arguments)
			for selection_arguments in (
				{**arguments, "session_id": "another-session"},
				{**arguments, "settings": {**arguments["settings"], "budget_seconds": 5}},
			):
				quality_feedback.deliver_feedback("PostToolUse", reports, **arguments)
				result = quality_feedback.deliver_feedback(
					"PostToolUse", reports, **selection_arguments
				)
				assert result is not None
				self.assertIn("a.py:80:89", result["hookSpecificOutput"]["additionalContext"])

	def test_repeated_integrity_findings_keep_unresolved_status_and_location(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			root = base / "project"
			root.mkdir()
			reports: list[dict[str, Any]] = [
				{
					"check": "integrity",
					"status": "failed",
					"root": str(root),
					"findings": [{"path": "merge.py", "line": 4}],
				}
			]
			arguments: dict[str, Any] = {
				"session_id": "integrity-delivery-test",
				"settings": {"provider_release": "v3.2.0", "enabled": ["integrity"]},
				"state_dir": base / "state",
				"evidence_dir": base / "evidence",
			}
			first = quality_feedback.deliver_feedback("PostToolUse", reports, **arguments)
			repeated = quality_feedback.deliver_feedback("PostToolUse", reports, **arguments)

			assert first is not None and repeated is not None
			context = repeated["hookSpecificOutput"]["additionalContext"]
			self.assertIn("Integrity FAILED", context)
			self.assertIn("unchanged findings", context)
			self.assertIn("verification repeated", context)
			self.assertIn("merge.py:4", context)
			self.assertIsNone(repeated.get("decision"))
			evidence = list((base / "evidence").glob("delivery-*.json"))
			self.assertEqual(len(evidence), 1)
			self.assertIn("merge.py:4", evidence[0].read_text(encoding="utf-8"))

	def test_repeated_integrity_feedback_does_not_hide_new_type_findings(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			root = base / "project"
			root.mkdir()
			reports: list[dict[str, Any]] = [
				{
					"check": "integrity",
					"status": "failed",
					"root": str(root),
					"findings": [{"path": "merge.py", "line": 4}],
				},
				{"check": "types", "status": "passed", "root": str(root), "findings": []},
			]
			arguments: dict[str, Any] = {
				"session_id": "integrity-type-delivery-test",
				"settings": {
					"provider_release": "v3.2.0",
					"enabled": ["integrity", "types"],
				},
				"state_dir": base / "state",
				"evidence_dir": base / "evidence",
			}
			first = quality_feedback.deliver_feedback("PostToolUse", reports, **arguments)
			changed = deepcopy(reports)
			changed[1].update(
				status="failed",
				findings=[{"path": "module.py", "line": 12, "column": 3, "rule": "attr-defined"}],
			)
			repeated = quality_feedback.deliver_feedback("PostToolUse", changed, **arguments)

			assert first is not None and repeated is not None
			context = repeated["hookSpecificOutput"]["additionalContext"]
			self.assertIn("merge.py:4", context)
			self.assertIn("module.py:12:3 mypy attr-defined", context)
			self.assertNotIn("unchanged findings", context)
			self.assertNotIn("verification repeated", context)

	def test_clean_followup_resets_repeated_findings_and_ignores_phase_counters(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			reports, arguments = self.delivery_fixture(Path(directory))
			quality_feedback.deliver_feedback("PostToolUse", reports, **arguments)
			changed = deepcopy(reports)
			changed[0].update(elapsed_ms=87, process_count=0)
			changed[0]["files"][0].update(changed=True, input_sha256="d" * 64)
			repeated = quality_feedback.deliver_feedback("PostToolUse", changed, **arguments)
			assert repeated is not None
			self.assertIn("unchanged", repeated["hookSpecificOutput"]["additionalContext"])
			clean = deepcopy(reports)
			clean[0]["status"] = "passed"
			clean[0]["files"][0].update(status="passed", findings=[])
			self.assertIsNone(quality_feedback.deliver_feedback("PostToolUse", clean, **arguments))
			result = quality_feedback.deliver_feedback("PostToolUse", reports, **arguments)
			assert result is not None
			self.assertIn("a.py:80:89", result["hookSpecificOutput"]["additionalContext"])

	def test_uncertainty_security_and_state_failure_preserve_full_feedback(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			reports, arguments = self.delivery_fixture(base)
			quality_feedback.deliver_feedback("PostToolUse", reports, **arguments)
			for status in ("unchecked", "failed"):
				changed = deepcopy(reports)
				changed[1]["status"] = status
				result = quality_feedback.deliver_feedback("PostToolUse", changed, **arguments)
				assert result is not None
				self.assertIn("a.py:80:89", result["hookSpecificOutput"]["additionalContext"])
				self.assertEqual(result.get("decision"), "block" if status == "failed" else None)
			state = base / "state" / "feedback" / "latest.json"
			state.write_bytes(b"{broken")
			result = quality_feedback.deliver_feedback("PostToolUse", reports, **arguments)
			assert result is not None
			self.assertIn("a.py:80:89", result["hookSpecificOutput"]["additionalContext"])
			self.assertEqual(state.read_bytes(), b"{broken")
			arguments["state_dir"] = base / "project" / "state"
			quality_feedback.deliver_feedback("PostToolUse", reports, **arguments)
			self.assertFalse(arguments["state_dir"].exists())
		with tempfile.TemporaryDirectory() as directory:
			base = Path(directory)
			reports, arguments = self.delivery_fixture(base)
			arguments["evidence_dir"].write_bytes(b"unmanaged")
			quality_feedback.deliver_feedback("PostToolUse", reports, **arguments)
			result = quality_feedback.deliver_feedback("PostToolUse", reports, **arguments)
			assert result is not None
			self.assertIn("a.py:80:89", result["hookSpecificOutput"]["additionalContext"])
			self.assertEqual(arguments["evidence_dir"].read_bytes(), b"unmanaged")

	def test_secret_feedback_keeps_location_and_fingerprint_without_scanner_text(self) -> None:
		result = feedback(
			"PostToolUse",
			[
				{
					"check": "secrets",
					"status": "failed",
					"files": [
						{
							"path": "config.py",
							"findings": [
								{
									"check_id": "secrets.candidate",
									"line": 3,
									"fingerprint": "a" * 64,
									"message": "synthetic-private-fragment",
								}
							],
						}
					],
					"stderr": "synthetic-private-fragment",
				}
			],
		)
		assert result is not None
		context = result["hookSpecificOutput"]["additionalContext"]
		self.assertIn("config.py:3", context)
		self.assertIn("secrets.candidate", context)
		self.assertIn("a" * 64, context)
		self.assertIn("remove", context)
		self.assertNotIn("synthetic-private-fragment", json.dumps(result))

	def test_malformed_secret_feedback_is_unchecked_without_partial_findings(self) -> None:
		result = feedback(
			"PostToolUse",
			[
				{
					"check": "secrets",
					"status": "failed",
					"files": [
						{
							"path": "config.py",
							"findings": [
								{
									"check_id": "secrets.candidate",
									"line": 3,
									"fingerprint": "a" * 64,
								},
								{
									"check_id": "secrets.candidate",
									"line": 4,
									"fingerprint": "synthetic-private-fragment",
								},
							],
						}
					],
				}
			],
		)
		assert result is not None
		context = result["hookSpecificOutput"]["additionalContext"]
		self.assertIn("UNCHECKED", context)
		self.assertNotIn("config.py:3", context)
		self.assertNotIn("synthetic-private-fragment", json.dumps(result))

	def test_clean_and_inapplicable_results_are_silent(self) -> None:
		for status in ("passed", "not_applicable"):
			with self.subTest(status=status):
				self.assertIsNone(
					feedback("PostToolUse", [{"check": "ruff", "status": status, "files": []}])
				)

	def test_ruff_feedback_uses_model_context_and_final_rule_location(self) -> None:
		result = feedback(
			"PostToolUse",
			[
				{
					"check": "ruff",
					"status": "failed",
					"root": "/fixture",
					"files": [
						{
							"path": "a.py",
							"status": "failed",
							"findings": [
								{
									"rule": "F401",
									"line": 7,
									"column": 8,
									"action": "private-fragment",
								},
							],
						}
					],
					"stderr": "another-private-fragment",
				}
			],
		)
		assert result is not None
		self.assertEqual(result["hookSpecificOutput"]["hookEventName"], "PostToolUse")
		context = result["hookSpecificOutput"]["additionalContext"]
		self.assertIn("a.py:7:8", context)
		self.assertIn("F401", context)
		self.assertNotIn("private-fragment", json.dumps(result))
		self.assertNotIn("decision", result)

	def test_unknown_error_details_are_replaced_by_a_fixed_recovery_message(self) -> None:
		result = feedback(
			"PostToolUse", [{"check": "ruff", "status": "unchecked", "reason": "private-fragment"}]
		)
		assert result is not None
		context = result["hookSpecificOutput"]["additionalContext"]
		self.assertIn("UNCHECKED", context)
		self.assertNotIn("private-fragment", context)
		self.assertIn("restore", context.lower())

	def test_security_findings_preserve_blocking_without_echoing_source(self) -> None:
		result = feedback(
			"PostToolUse",
			[
				{
					"check": "legacy_security",
					"status": "failed",
					"files": [{"path": "a.py", "line": 2}],
					"reason": "private-fragment",
				}
			],
		)
		assert result is not None
		self.assertEqual(result["decision"], "block")
		self.assertIn("security", result["reason"].lower())
		self.assertNotIn("private-fragment", json.dumps(result))

	def test_large_feedback_retains_full_source_free_evidence_outside_project(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			reports = [
				{
					"check": "ruff",
					"status": "failed",
					"files": [
						{
							"path": "a.py",
							"status": "failed",
							"findings": [
								{"rule": "F401", "line": index + 1, "column": 1}
								for index in range(200)
							],
						}
					],
				}
			]
			result = feedback("PostToolUse", reports, evidence_dir=Path(directory))
			assert result is not None
			context = result["hookSpecificOutput"]["additionalContext"]
			self.assertLessEqual(len(context), 6000)
			self.assertIn("Full", context)
			files = list(Path(directory).glob("*.json"))
			self.assertEqual(len(files), 1)
			retained = files[0].read_text(encoding="utf-8")
			self.assertIn("a.py:200:1", retained)

	def test_feedback_formats_reports_after_the_previous_thirty_two_item_limit(self) -> None:
		reports: list[dict[str, Any]] = [
			{"check": "attribution", "status": "unchecked", "reason": "stale_result"},
			*[
				{
					"check": "types",
					"status": "failed",
					"findings": [
						{
							"path": f"project-{index:02}.py",
							"line": index + 1,
							"column": 1,
							"rule": "attr-defined",
						}
					],
				}
				for index in range(32)
			],
		]
		result = feedback("PostToolUse", reports)
		assert result is not None
		context = result["hookSpecificOutput"]["additionalContext"]
		self.assertIn("project-31.py:32:1 mypy attr-defined", context)
