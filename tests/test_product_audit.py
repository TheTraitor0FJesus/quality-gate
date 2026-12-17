"""Product and release audits require complete history."""

from pathlib import Path
from types import SimpleNamespace
from typing import Literal, cast

import pytest

from quality_gate.checks import integrity, secrets
from quality_gate.core.contracts import CheckResult, Status, load_manifest
from quality_gate.environments.launcher import PreparedEnvironment
from quality_gate.execution import runner, runner_domain, runner_process, runner_web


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

	monkeypatch.setattr(runner_process, "required_documents_result", lambda *_: passed("documents"))
	monkeypatch.setattr(integrity, "git_integrity_results", lambda *_, **__: [])
	monkeypatch.setattr(integrity, "workflow_result", lambda *_, **__: passed("workflow"))
	monkeypatch.setattr(integrity, "documentation_results", lambda *_, **__: [])
	monkeypatch.setattr(runner_web, "web_budget_results", lambda *_, **__: [])
	monkeypatch.setattr(secrets, "secret_candidate_result", lambda *_, **__: passed("candidate"))
	monkeypatch.setattr(
		secrets,
		"secret_audit_result",
		record_history,
	)
	monkeypatch.setattr(
		secrets, "secret_history_result", lambda *_, **__: pytest.fail("range-only history")
	)
	monkeypatch.setattr(runner_process, "_ci_history_refs", lambda *_, **__: (None, None))
	results = runner_domain._OperationResults(root)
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
