"""Product and release audits require complete history."""

from pathlib import Path
from types import SimpleNamespace
from typing import Literal, cast

import pytest

from quality_gate import runner
from quality_gate.contracts import CheckResult, Status, load_manifest
from quality_gate.launcher import PreparedEnvironment


@pytest.mark.parametrize("mode", ["product", "audit"])
def test_product_and_release_audits_scan_full_history(
	monkeypatch: pytest.MonkeyPatch, mode: Literal["product", "audit"]
) -> None:
	root = Path(__file__).parent / "fixtures" / "valid"
	manifest = load_manifest(root)
	seen: list[object] = []

	def passed(check_id: str) -> CheckResult:
		return CheckResult(check_id, Status.PASSED, "passed")

	def record_history(*args: object, **kwargs: object) -> CheckResult:
		seen.append("full-history")
		return passed("audit")

	monkeypatch.setattr(runner, "required_documents_result", lambda *_: passed("documents"))
	monkeypatch.setattr(runner, "git_integrity_results", lambda *_, **__: [])
	monkeypatch.setattr(runner, "workflow_result", lambda *_, **__: passed("workflow"))
	monkeypatch.setattr(runner, "documentation_results", lambda *_, **__: [])
	monkeypatch.setattr(runner, "web_budget_results", lambda *_, **__: [])
	monkeypatch.setattr(runner, "secret_candidate_result", lambda *_, **__: passed("candidate"))
	monkeypatch.setattr(
		runner,
		"secret_audit_result",
		record_history,
	)
	monkeypatch.setattr(
		runner, "secret_history_result", lambda *_, **__: pytest.fail("range-only history")
	)
	monkeypatch.setattr(runner, "_ci_history_refs", lambda *_, **__: (None, None))
	results = runner._OperationResults(root)
	runner._append_snapshot_baseline_checks(root, manifest, results, repository_root=root)
	runner._append_snapshot_secret_checks(
		root,
		manifest,
		cast(PreparedEnvironment, SimpleNamespace()),
		results,
		repository_root=root,
		base=None,
		head=None,
		mode=mode,
	)
	assert seen == ["full-history"]
