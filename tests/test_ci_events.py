"""Independent decisions at the point where both CI jobs can still execute."""

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from cli_feature_support72 import REPOSITORY, _disposable_repository, _git
from test_ci_plan import (
	PIN,
	PROVIDER,
	REPOSITORY_NAME,
	REUSABLE,
	WORKFLOW,
	_actions_api,
	_actions_jobs,
	_baseline,
	_commit,
)

from quality_gate.ci.ci_plan import Context, decide, select


def _run(head: str) -> dict[str, Any]:
	return {
		"id": 123,
		"run_attempt": 1,
		"status": "completed",
		"conclusion": "success",
		"path": WORKFLOW,
		"event": "pull_request",
		"head_sha": head,
		"head_branch": "feature",
		"repository": {"full_name": REPOSITORY_NAME},
		"pull_requests": [{"number": 7, "head": {"sha": head}}],
		"referenced_workflows": [{"path": f"{PROVIDER}/{REUSABLE}@{PIN}", "sha": PIN}],
	}


def _pr(head: str) -> Context:
	return Context(REPOSITORY_NAME, PIN, "linux", "main", "pull_request", 7, head, "main")


@pytest.mark.parametrize("squash", [True, False])
def test_markdown_merge_needs_both_verified_exceptions(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, squash: bool
) -> None:
	from quality_gate.ci_check import execute
	from quality_gate.core.contracts import Status

	root, guide, base = _baseline(tmp_path, migrated=False)
	guide.write_text("# app guide", encoding="utf-8")
	head = _commit(root)
	assert _git(root, "checkout", "--detach", base).returncode == 0
	assert (
		_git(
			root,
			"-c",
			"user.name=Test",
			"-c",
			"user.email=t@example.org",
			"merge",
			"--no-ff",
			"--no-commit",
			head,
		).returncode
		== 0
	)
	merge = _commit(root)
	pr = _pr(head)
	first = select(root, pr, merge, base, lambda _: {})
	assert first.selection == "markdown" and first.proof and not first.key
	monkeypatch.setenv("GITHUB_ACTIONS", "true")
	verdict = execute(root, merge, base, first)
	assert verdict.exit_code == 0, [
		(r.check_id, r.summary)
		for r in verdict.results
		if r.status not in {Status.PASSED, Status.NOT_APPLICABLE}
	]
	results = {item.check_id: item for item in verdict.results}
	for check in ("ruff", "format", "mypy", "deptry"):
		item = results["python.component_1." + check]
		assert item.status == Status.NOT_APPLICABLE and "Markdown" in item.summary
	for check in ("secrets.history", "repository.documentation.links", "repository.workflow"):
		assert results[check].status == Status.PASSED
	sha = head if squash else merge
	jobs = _actions_jobs(f"Markdown {first.proof} {merge}")
	merged: dict[str, Any] = {}
	api = _actions_api(_run(head), jobs, merged)
	push = replace(pr, event="push")
	assert decide(root, push, sha, base, api, "static").selection == "fresh"
	merged.update(
		number=7, merged=True, merge_commit_sha=sha, base={"ref": "main"}, head={"sha": head}
	)
	assert decide(root, push, sha, base, api, "pytest").selection == "markdown"
	assert decide(root, push, sha, base, lambda _: {}, "pytest").selection == "fresh"
	jobs[2]["steps"] = []
	assert decide(root, push, sha, base, api, "static").selection == "fresh"
	assert not select(root, replace(pr, target="other"), merge, base, api).proof


@pytest.mark.parametrize("loss", ["newer", "unavailable", "attempt", "pytest"])
def test_decision_rechecks_only_bound_attempt_before_fallback(tmp_path: Path, loss: str) -> None:
	root, _, base = _baseline(tmp_path, migrated=False)
	(root / "app/main.py").write_text("answer=42", encoding="utf-8")
	head = _commit(root)
	pr = replace(_pr(head), edited=True)
	first = select(root, pr, head, base, lambda _: {})
	jobs = _actions_jobs(f"Verified PR {first.proof} {head}")
	run = _run(head)
	api = _actions_api(run, jobs, {})
	listed = False

	def changing(path: str) -> dict[str, Any]:
		nonlocal listed
		if path.endswith("/runs/123"):
			if loss == "unavailable":
				raise OSError("timeout")
			if loss == "attempt":
				return dict(run, run_attempt=2)
			if loss == "pytest":
				jobs[2]["steps"] = []
		result = api(path)
		if "workflow_runs" in result and loss == "newer":
			if listed:
				result["workflow_runs"] = [dict(run, id=124), run]
			listed = True
		return result

	plan = decide(root, pr, head, base, changing, "pytest")
	assert plan.run == (123 if loss == "newer" else 0)
	listed = False
	assert plan.selection == ("reuse" if loss == "newer" else "fresh")
	assert decide(root, pr, head, base, changing, "static").selection == (
		"reuse" if loss in {"newer", "pytest"} else "fresh"
	)


@pytest.mark.parametrize("count", [1, 10])
def test_exact_groups_do_not_depend_on_changed_content_limits(tmp_path: Path, count: int) -> None:
	root, _, base = _baseline(tmp_path, migrated=False)
	manifest = root / "quality-gate.toml"
	source = manifest.read_text(encoding="utf-8")
	if count == 1:
		(root / "app/requirements.txt").write_text("idna==3.10", encoding="utf-8")
		source = source.replace(
			"dependency_inputs = []", 'dependency_inputs = ["app/requirements.txt"]'
		)
	else:
		section = "[[python]]" + source.split("[[python]]")[1]
		for index in range(1, count):
			path = root / f"tool{index}"
			path.mkdir()
			(path / "tests").mkdir()
			(path / "tests/test_tool.py").write_text("def test_ok(): assert True", encoding="utf-8")
			source += section.replace('"app"', f'"tool{index}"').replace(
				'["tests", "tests/extra"]', f'["tool{index}/tests"]'
			)
	manifest.write_text(source, encoding="utf-8")
	for index in range(65):
		(root / f"app/mod{index}.py").write_text("answer=42", encoding="utf-8")
	(root / "pyproject.toml").write_text("[tool.ruff]", encoding="utf-8")
	test = root / "tests/test_app.py"
	test.write_text(
		"from math import sqrt\ndef test_example(): assert sqrt(4)==2", encoding="utf-8"
	)
	head = _commit(root)
	pr = replace(_pr(head), edited=True, resolved="installed-a")
	proof = select(root, pr, head, base, lambda _: {}, group="static").proof
	assert proof
	jobs = _actions_jobs(f"Verified PR {proof} {head}")
	api = _actions_api(_run(head), jobs, {})
	for group in ("static", "pytest"):
		assert select(root, pr, head, base, api, group=group).selection == "reuse"
		assert (
			select(
				root, replace(pr, resolved="installed-b"), head, base, api, group=group
			).selection
			== "fresh"
		)
	test.write_text("import os\ndef test_event(): assert os.getenv('GITHUB_SHA')", encoding="utf-8")
	changed = _commit(root)
	assert not select(root, replace(pr, head=changed), changed, base, api, group="pytest").proof


def test_installed_dependencies_and_named_caller_with_other_jobs(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	from quality_gate.ci.ci_inputs import installed_key
	from quality_gate.environments.launcher import prepare

	root, _, _ = _baseline(tmp_path, migrated=False)
	caller = root / WORKFLOW
	caller.write_text(
		caller.read_text(encoding="utf-8")
		.replace("  quality-gate:", "  shared-quality-gate:")
		.replace("    name: Quality Gate", "    name: Shared Quality Gate")
		+ "  service:\n    name: Runtime service checks\n"
		"    runs-on: ubuntu-latest\n    steps:\n      - run: echo check\n"
		"  aggregate:\n    name: Quality Gate\n"
		"    runs-on: ubuntu-latest\n    steps:\n      - run: echo result\n",
		encoding="utf-8",
	)
	manifest = root / "quality-gate.toml"
	manifest.write_text(
		manifest.read_text(encoding="utf-8").replace(
			"dependency_inputs = []",
			'dependency_inputs = ["app/requirements.txt","app/requirements-dev.txt"]',
		),
		encoding="utf-8",
	)
	(root / "app/requirements.txt").write_text("packaging", encoding="utf-8")
	(root / "app/requirements-dev.txt").write_text("pytest", encoding="utf-8")
	base = _commit(root)
	(root / "app/main.py").write_text("answer=42", encoding="utf-8")
	head = _commit(root)
	pr = replace(_pr(head), edited=True)
	monkeypatch.setenv("PIP_NO_INDEX", "1")
	assert not installed_key(root, "linux", "static")
	prepared = prepare(root, create_runtimes=True)
	assert installed_key(root, "linux", "static")
	first = decide(root, pr, head, base, lambda _: {}, "static")
	assert first.proof
	jobs = _actions_jobs(f"Verified PR {first.proof} {head}")
	for job in jobs:
		job["name"] = "Shared " + job["name"]
	jobs.extend([{"name": "Quality Gate"}, {"name": "Runtime service checks"}])
	api = _actions_api(_run(head), jobs, {})
	assert decide(root, pr, head, base, api, "static").selection == "reuse"
	(prepared.runtimes[0].path / "lib/python3.12/site-packages/changed.py").write_text(
		"new", encoding="utf-8"
	)
	assert decide(root, pr, head, base, api, "static").selection == "fresh"


def test_provider_markdown_merge_requires_same_trusted_provider_tree(tmp_path: Path) -> None:
	root, guide, _ = _baseline(tmp_path, migrated=False)
	(root / WORKFLOW).rename(root / REUSABLE)
	(root / REUSABLE).write_bytes((REPOSITORY / REUSABLE).read_bytes())
	base = _commit(root)
	guide.write_text("# app updated", encoding="utf-8")
	head = _commit(root)
	pr = replace(_pr(head), repository=PROVIDER, pin="a" * 40)
	first = select(root, pr, head, base, lambda _: {})
	assert first.selection == "markdown" and first.proof
	jobs = _actions_jobs(f"Markdown {first.proof} {pr.pin}")
	for job in jobs:
		job["name"] = job["name"].removeprefix("Quality Gate / ")
	run = _run(head)
	run.update(repository={"full_name": PROVIDER}, path=REUSABLE, referenced_workflows=[])
	merged = {
		"number": 7,
		"merged": True,
		"merge_commit_sha": head,
		"head": {"sha": head},
		"base": {"ref": "main"},
	}
	api = _actions_api(run, jobs, merged)
	push = replace(pr, event="push", pin=head)
	assert decide(root, push, head, base, api, "static").selection == "markdown"
	run["path"] = WORKFLOW
	assert decide(root, push, head, base, api, "static").selection == "fresh"
	run["path"] = REUSABLE
	guide.write_text("# app changed", encoding="utf-8")
	changed = _commit(root)
	# Keep the attested merge and base valid; only the PR source tree disagrees.
	run["head_sha"] = changed
	run["pull_requests"][0]["head"]["sha"] = changed
	merged["head"] = {"sha": changed}
	attested = select(root, replace(pr, head=changed), head, base, lambda _: {})
	assert attested.selection == "markdown" and attested.proof
	for job in jobs:
		job["steps"][0]["name"] = f"Markdown {attested.proof} {pr.pin}"
	assert decide(root, push, head, base, api, "pytest").selection == "fresh"


def test_empty_targets_cannot_certify_executed_analysis(tmp_path: Path) -> None:
	root = _disposable_repository(tmp_path, "valid")
	base = _commit(root)
	(root / "config.txt").write_text("new", encoding="utf-8")
	head = _commit(root)
	plan = select(root, _pr(head), head, base, lambda _: {}, group="static")
	assert plan.selection == "fresh" and not plan.proof and not plan.key


def test_process_randomized_iteration_only_blocks_test_evidence(tmp_path: Path) -> None:
	root, _, base = _baseline(tmp_path, migrated=False)
	(root / "tests/test_app.py").write_text(
		'def test_order(): assert [s for s in {"a","b"}]==["a","b"]', encoding="utf-8"
	)
	head = _commit(root)
	pr = _pr(head)
	assert select(root, pr, head, base, lambda _: {}, group="static").proof
	tests = select(root, pr, head, base, lambda _: {}, group="pytest")
	assert not tests.key and not tests.proof
