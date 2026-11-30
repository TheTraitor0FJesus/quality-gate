from __future__ import annotations

from .quality_feedback_fixture import (
	Path,
	_ActionableFeedbackBase,
	feedback,
	json,
	patch,
	quality_feedback,
	tempfile,
)


class ActionableFeedback(_ActionableFeedbackBase):
	def test_types_dependency_failure_preserves_reason_and_input_scope(self) -> None:
		with tempfile.TemporaryDirectory() as directory:
			root = Path(directory)
			result = feedback(
				"Stop",
				[
					{
						"check": "types",
						"status": "unchecked",
						"reason": "dependencies",
						"root": str(root),
						"input_paths": ["bot/tests/test_http_utils.py"],
					}
				],
				evidence_dir=root,
			)
			assert result is not None
			context = result["hookSpecificOutput"]["additionalContext"]
			self.assertIn("reason=dependencies", context)
			self.assertIn("dependencies and typing stubs", context)
			self.assertIn(str(root), context)
			self.assertIn("bot/tests/test_http_utils.py", context)
			self.assertIn("Otherwise pause the task", context)

	def test_types_io_does_not_misidentify_integrity_as_the_failed_check(self) -> None:
		result = feedback("Stop", [{"check": "types", "status": "unchecked", "reason": "io"}])
		assert result is not None
		context = result["hookSpecificOutput"]["additionalContext"]
		self.assertIn("reason=io", context)
		self.assertNotIn("retry integrity verification", context)

	def test_unchecked_scope_rejects_unsafe_paths_and_unknown_reason_text(self) -> None:
		result = feedback(
			"Stop",
			[
				{
					"check": "types",
					"status": "unchecked",
					"reason": "private-fragment",
					"root": "invalid\nprivate-fragment",
					"input_paths": ["../private-fragment", "bad\nprivate-fragment"],
				}
			],
		)
		assert result is not None
		self.assertNotIn("private-fragment", json.dumps(result))

	def test_incomplete_verification_has_recovery_and_explicit_action(self) -> None:
		result = feedback(
			"PostToolUse", [{"check": "types", "status": "unchecked", "reason": "runtime"}]
		)
		assert result is not None
		context = result["hookSpecificOutput"]["additionalContext"]
		self.assertIn("types UNCHECKED", context)
		self.assertIn("ACTION REQUIRED", context)
		self.assertIn("Immediately report", context)
		self.assertIn("repository, affected paths", context)
		self.assertIn("source-free evidence path", context)
		self.assertIn("Otherwise pause the task and await the user's instructions", context)
		self.assertIn("Do not claim verification passed", context)
		self.assertIn("user has already authorized diagnosing or repairing", context)
		self.assertIn("continue within that authorized scope", context)
		self.assertIn("do not require renewed approval", context)

	def test_findings_do_not_claim_incomplete_verification(self) -> None:
		result = feedback("Stop", [{"check": "integrity", "status": "failed"}])
		assert result is not None
		context = result["hookSpecificOutput"]["additionalContext"]
		self.assertIn("Fix the reported findings within the task scope", context)
		self.assertIn("The hook will check the next edit automatically", context)
		self.assertNotIn("rerun", context)
		self.assertNotIn("repeat verification", context)
		self.assertNotIn("UNCHECKED", context)
		self.assertNotIn("Pause the task", context)

	def test_missing_diagnostics_require_reporting_even_for_a_failed_status(self) -> None:
		for check in ("types", "secrets"):
			with self.subTest(check=check):
				result = feedback("Stop", [{"check": check, "status": "failed"}])
				assert result is not None
				context = result["hookSpecificOutput"]["additionalContext"]
				self.assertIn("UNCHECKED", context)
				self.assertIn("Otherwise pause the task and await the user's instructions", context)

	def test_truncation_keeps_reporting_instruction_for_late_unchecked_results(self) -> None:
		reports = [
			{"check": "attribution", "status": "unchecked", "reason": "runtime"} for _ in range(100)
		]
		with tempfile.TemporaryDirectory() as directory:
			for unavailable in (False, True):
				with (
					self.subTest(storage_unavailable=unavailable),
					patch.object(
						quality_feedback,
						"atomic_json",
						side_effect=OSError("private-fragment") if unavailable else None,
					),
				):
					result = feedback("Stop", reports, evidence_dir=Path(directory))
					assert result is not None
					context = result["hookSpecificOutput"]["additionalContext"]
					self.assertLessEqual(len(context), 6000)
					self.assertIn(
						"Otherwise pause the task and await the user's instructions", context
					)
					self.assertNotIn("private-fragment", context)

	def test_clean_pending_and_inapplicable_results_remain_silent(self) -> None:
		for status in ("passed", "pending", "not_applicable"):
			with self.subTest(status=status):
				self.assertIsNone(feedback("PostToolUse", [{"check": "types", "status": status}]))
