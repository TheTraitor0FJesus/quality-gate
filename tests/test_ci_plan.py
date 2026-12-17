"""Exercise the pinned planner with real Git trees and a controlled Actions API."""

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from cli_feature_support72 import REPOSITORY, _disposable_repository, _git

from quality_gate.ci.ci_plan import Context, decide, select
from quality_gate.core.contracts import Verdict

PIN = "a" * 40
REPOSITORY_NAME = "example/project"
PROVIDER = "TheTraitor0FJesus/quality-gate"
WORKFLOW = ".github/workflows/quality-gate.yml"
REUSABLE = ".github/workflows/quality.yml"


def _actions_jobs(marker: str) -> list[dict[str, Any]]:
	return [
		{
			"name": f"Quality Gate / {name}",
			"status": "completed",
			"conclusion": "success",
			"run_id": 123,
			"started_at": "2026-01-01T00:00:00Z",
			"completed_at": "2026-01-01T00:01:00Z",
			"steps": [{"name": marker, "conclusion": "success"}],
		}
		for name in ("Verify candidate", "Quality checks", "Full pytest", "Quality Gate")
	]


def _actions_api(
	run: dict[str, Any], jobs: list[dict[str, Any]], merged: dict[str, Any]
) -> Callable[[str], dict[str, Any]]:
	def api(path: str) -> dict[str, Any]:
		if path.endswith("/runs/123"):
			return run
		if path.endswith("/pulls"):
			return {"pulls": run["pull_requests"] if merged else []}
		if path.endswith("/pulls/7"):
			return merged
		if path.endswith("/attempts/1/jobs"):
			return {"jobs": jobs, "total_count": len(jobs)}
		return {"workflow_runs": [run]}

	return api


def _commit(root: Path) -> str:
	assert _git(root, "add", ".").returncode == 0
	result = _git(
		root, "-c", "user.name=Test", "-c", "user.email=t@example.org", "commit", "-m", "fixture"
	)
	assert result.returncode == 0, result.stderr
	return _git(root, "rev-parse", "HEAD").stdout.strip()


def _baseline(tmp_path: Path, *, migrated: bool) -> tuple[Path, Path, str]:
	root = _disposable_repository(tmp_path, "python-tests")
	from quality_gate.core.contracts import load_manifest

	manifest = root / "quality-gate.toml"
	manifest.write_text(
		manifest.read_text(encoding="utf-8").replace(
			"v2.0.1", load_manifest(REPOSITORY).policy_release
		),
		encoding="utf-8",
	)
	template = (REPOSITORY / "templates/quality.yml").read_text(encoding="utf-8")
	if migrated:
		from quality_gate.checks.consumer_workflow import update_document

		previous = template.replace("  workflow_dispatch:\n", "").replace(
			"<40-character-commit-sha>", "b" * 40
		)
		caller = update_document(previous, PROVIDER, PIN, "5.3.0")
	else:
		caller = template.replace("<40-character-commit-sha>", PIN)
	(root / REUSABLE).unlink(missing_ok=True)
	(root / WORKFLOW).write_text(caller, encoding="utf-8")
	guide = root / "README.md"
	guide.write_text("# app\n", encoding="utf-8")
	base = _commit(root)
	return root, guide, base


def _assert_reused_python(verdict: Verdict) -> None:
	observed = {item.check_id: item.telemetry for item in verdict.results}
	for check in (
		"secrets.candidate",
		"secrets.history",
		"repository.workflow",
		"repository.documentation.links",
	):
		timing = observed[check]
		assert timing and timing.disposition == "executed"
	for check in ("python.component_1.ruff", "python.component_1.mypy"):
		timing = observed[check]
		assert timing and timing.disposition == "reused"


@pytest.mark.parametrize(
	("migrated", "dispatch_path"),
	[(False, WORKFLOW), (False, f"{WORKFLOW}@main"), (True, WORKFLOW)],
)
def test_only_successful_compatible_actions_authorize_reuse(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch, migrated: bool, dispatch_path: str
) -> None:

	root, guide, base = _baseline(tmp_path, migrated=migrated)
	context = Context(REPOSITORY_NAME, PIN, "linux-python-identity", "main")
	full = select(root, context, base, None, lambda _: pytest.fail("manual consulted history"))
	assert full.selection == "fresh" and full.key
	guide.write_text("# app guide\n", encoding="utf-8")
	head = _commit(root)
	run: dict[str, Any] = {
		"id": 123,
		"status": "completed",
		"conclusion": "success",
		"run_attempt": 1,
		"event": "workflow_dispatch",
		"path": dispatch_path,
		"head_branch": "main",
		"head_sha": base,
		"repository": {"full_name": REPOSITORY_NAME},
		"referenced_workflows": [{"path": f"{PROVIDER}/{REUSABLE}@{PIN}", "sha": PIN}],
	}
	jobs = _actions_jobs(f"Fresh Python {full.key}")
	api = _actions_api(run, jobs, {})

	assert select(root, context, head, base, api).selection == "reuse"
	push = replace(context, event="push")
	assert select(root, push, head, base, api).selection == "reuse"
	assert select(root, context, head, base, lambda _: {}).selection == "fresh"
	guide.write_text("# app second change\n", encoding="utf-8")
	next_head = _commit(root)
	run.update(
		event="pull_request",
		path=f"{WORKFLOW}@feature" if dispatch_path != WORKFLOW else WORKFLOW,
		head_sha=head,
		head_branch="feature",
		pull_requests=[
			{"base": {"sha": base, "ref": "main"}, "head": {"sha": head, "ref": "feature"}}
		],
	)
	assert select(root, context, next_head, base, api).selection == "reuse"
	run["path"] = f"{WORKFLOW}@main"
	assert select(root, context, next_head, base, api).selection == "fresh"
	run["head_branch"] = "main"
	assert select(root, context, next_head, base, api).selection == "fresh"
	run["path"] = WORKFLOW
	run["pull_requests"] = []
	assert select(root, context, next_head, base, api).selection == "fresh"
	run.update(event="workflow_dispatch", head_sha=base, head_branch="main", path=dispatch_path)
	assert _git(root, "checkout", "--detach", head).returncode == 0
	for key, bad in (
		("conclusion", "cancelled"),
		("referenced_workflows", []),
		("head_sha", head),
		("path", ".github/workflows/untrusted.yml"),
		("path", f"{WORKFLOW}@other"),
		("path", f"{WORKFLOW}@main@other"),
		("path", ".github/workflows/untrusted.yml@main"),
	):
		saved = run[key]
		run[key] = bad
		assert select(root, context, head, base, api).selection == "fresh"
		run[key] = saved
	for key, bad_job in (("conclusion", "skipped"), ("steps", [])):
		previous = jobs[2][key]
		jobs[2][key] = bad_job
		assert select(root, context, head, base, api).selection == "fresh"
		jobs[2][key] = previous
	other_pin = Context(REPOSITORY_NAME, "b" * 40, context.runtime, "main")
	assert select(root, other_pin, head, base, api).selection == "fresh"
	other = Context(REPOSITORY_NAME, PIN, "another interpreter", "main")
	assert select(root, other, head, base, api).selection == "fresh"
	from quality_gate.ci_check import execute

	monkeypatch.setenv("GITHUB_ACTIONS", "true")
	verdict = execute(root, head, base, decide(root, context, head, base, api, "static"))
	assert verdict.exit_code == 0, verdict.results
	assert not (root / "temp/quality-gate-runtimes").exists()
	_assert_reused_python(verdict)
	(root / "app/main.py").write_text("answer = 42\n", encoding="utf-8")
	assert _git(root, "add", "app").returncode == 0
	changed = execute(root, head, base, decide(root, context, head, base, api, "static"))
	assert any(
		item.check_id == "candidate.snapshot" and "captured index" in item.summary
		for item in changed.results
	)
	jobs.pop()
	assert select(root, context, head, base, api).selection == "fresh"


@pytest.mark.parametrize(
	("path", "ordinary"),
	[
		("docs/guide.md", True),
		("README.md", True),
		("docs/fixture.md", False),
		("tests/fixture.md", False),
		("skills/demo/SKILL.md", False),
		("docs/data/content.md", False),
		("app/main.py", False),
		("tests/test_app.py", False),
		("requirements.txt", False),
		("config.toml", False),
		("unknown", False),
		("web/src/client.js", True),
		("web/tool.js", False),
		("web/vite.config.js", False),
	],
)
def test_language_inputs_retain_paths_modes_and_non_document_content(
	tmp_path: Path,
	path: str,
	ordinary: bool,
) -> None:
	from quality_gate.core.contracts import WebComponent, load_manifest
	from quality_gate.process.adaptive import candidate_inputs

	root = _disposable_repository(tmp_path, "python-tests")
	web = WebComponent("site", "web", ("src/*.js",), (), (), 10, 10, 10, 10)
	manifest = replace(load_manifest(root), web=(web,))
	target = root / path
	target.parent.mkdir(parents=True, exist_ok=True)
	target.write_text("before", encoding="utf-8")
	before = candidate_inputs(root, manifest, commit=_commit(root))
	target.write_text("after", encoding="utf-8")
	after = candidate_inputs(root, manifest, commit=_commit(root))
	assert before and after and before.candidate != after.candidate
	assert (before.python == after.python) is ordinary
	if ordinary:
		target.chmod(0o755)
		changed = candidate_inputs(root, manifest, commit=_commit(root))
		assert changed and changed.python != after.python
		target.chmod(0o644)
		target.rename(target.with_name("another.md"))
		renamed = candidate_inputs(root, manifest, commit=_commit(root))
		assert renamed and renamed.python != after.python
		target.with_name("another.md").unlink()
		deleted = candidate_inputs(root, manifest, commit=_commit(root))
		assert deleted and deleted.python != after.python


@pytest.mark.parametrize("fixture", ["reader", "alias", "shadow", "doctest", "no-targets"])
def test_uncertain_test_inputs_or_empty_analysis_cannot_certify_reuse(
	tmp_path: Path, fixture: str
) -> None:

	root = _disposable_repository(tmp_path, "valid" if fixture == "no-targets" else "python-tests")
	(root / "README.md").write_text("expected", encoding="utf-8")
	if fixture == "reader":
		(root / "tests/test_app.py").write_text(
			"from pathlib import Path\n\ndef test_readme() -> None:\n"
			'\tassert Path("README.md").read_text() == "expected"\n',
			encoding="utf-8",
		)
	elif fixture == "alias":
		(root / "tests/test_app.py").write_text(
			"def read(): pass\nread = open\ndef test_input():\n"
			'    assert [line for line in read("README.md")] == ["expected"]\n',
			encoding="utf-8",
		)
	elif fixture == "shadow":
		manifest = root / "quality-gate.toml"
		manifest.write_text(
			manifest.read_text(encoding="utf-8") + '\nanalysis_paths = ["os/path.py"]\n',
			encoding="utf-8",
		)
		(root / "os").mkdir()
		(root / "os/path.py").write_text("", encoding="utf-8")
		(root / "tests/test_app.py").write_text(
			"from os.path import getsize\n\ndef test_input() -> None:\n"
			'\tassert getsize("README.md") == 8\n',
			encoding="utf-8",
		)
	elif fixture == "doctest":
		(root / "pytest.ini").write_text(
			"[pytest]\naddopts = --doctest-glob=*.md README.md\n", encoding="utf-8"
		)
	sha = _commit(root)
	context = Context(REPOSITORY_NAME, PIN, "linux", "main")
	full = select(root, context, sha, None, lambda _: pytest.fail("unexpected API lookup"))
	assert full.selection == "fresh" and not full.key


def _verify_edit_route(
	root: Path,
	merge: str,
	pull: dict[str, Any],
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	import json

	from quality_gate.ci import ci_plan
	from quality_gate.core.workflow_yaml import workflow_document

	event = root.parent / "event.json"
	output = root.parent / "outputs"
	monkeypatch.chdir(root)
	for key, value in {
		"GITHUB_EVENT_NAME": "pull_request",
		"GITHUB_EVENT_PATH": str(event),
		"GITHUB_REPOSITORY": REPOSITORY_NAME,
		"GITHUB_SHA": merge,
		"GITHUB_OUTPUT": str(output),
		"PROVIDER_SHA": PIN,
		"DEFAULT_BRANCH": "main",
		"PLAN_BASE": pull["base"]["sha"],
		"ImageVersion": "linux-fixture",
		"PYTHON_OVERRIDE": "",
	}.items():
		monkeypatch.setenv(key, value)
	jobs = workflow_document((REPOSITORY / REUSABLE).read_text(encoding="utf-8"))["jobs"]
	assert jobs["plan"]["outputs"]["setup"] == "${{ steps.selection.outputs.setup }}"
	for job in ("quality-checks", "pytest"):
		step = next(item for item in jobs[job]["steps"] if item["name"].startswith("Verified PR "))
		assert step["name"] == "Verified PR ${{ steps.decision.outputs.proof }} ${{ github.sha }}"
		assert "steps.decision.outputs.selection == 'fresh'" in step["if"]
		assert "steps.decision.outputs.proof != ''" in step["if"]
	for changed in ("title", "base"):
		event.write_text(
			json.dumps(
				{"action": "edited", "pull_request": pull, "changes": {changed: {"from": "old"}}}
			),
			encoding="utf-8",
		)
		output.write_text("", encoding="utf-8")
		ci_plan.main()
		values = dict(
			line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines()
		)
		if changed == "title":
			assert values["selection"] == "reuse" and values["run"] == "123"
		else:
			assert values["selection"] == "fresh" and values["proof"]


def _assert_independent_groups(
	root: Path,
	edit: Context,
	merge: str,
	base: str,
	api: Callable[[str], dict[str, Any]],
	jobs: list[dict[str, Any]],
	key: str,
) -> None:
	jobs[2]["steps"] = [{"name": "Fresh Python " + key, "conclusion": "success"}]
	assert select(root, edit, merge, base, api).selection == "fresh"
	assert select(root, edit, merge, base, api, group="static").selection == "reuse"
	assert select(root, edit, merge, base, api, group="pytest").selection == "fresh"
	jobs[2]["steps"] = jobs[1]["steps"]
	jobs[1]["steps"] = []
	assert select(root, edit, merge, base, api, group="pytest").selection == "reuse"
	assert select(root, edit, merge, base, api, group="static").selection == "fresh"
	jobs[1]["steps"] = jobs[2]["steps"]


def test_verified_merge_inputs_cover_edits_and_squash_but_not_direct_code(
	tmp_path: Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	from quality_gate.ci import ci_plan

	root, _, base = _baseline(tmp_path, migrated=True)
	(root / "app/main.py").write_text("answer = 42\n", encoding="utf-8")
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
			head,
			"-m",
			"proposed",
		).returncode
		== 0
	)
	merge = _git(root, "rev-parse", "HEAD").stdout.strip()
	monkeypatch.setenv("ImageVersion", "linux-fixture")
	monkeypatch.setenv("PYTHON_OVERRIDE", "")
	context = Context(REPOSITORY_NAME, PIN, ci_plan.runtime_key(), "main")
	pull = {"number": 7, "head": {"sha": head}, "base": {"ref": "main", "sha": base}}
	run: dict[str, Any] = {
		"id": 123,
		"status": "completed",
		"conclusion": "success",
		"run_attempt": 1,
		"event": "pull_request",
		"path": WORKFLOW,
		"head_branch": "feature",
		"head_sha": head,
		"repository": {"full_name": REPOSITORY_NAME},
		"pull_requests": [pull],
		"referenced_workflows": [{"path": f"{PROVIDER}/{REUSABLE}@{PIN}", "sha": PIN}],
	}
	pr = replace(context, event="pull_request", number=7, head=head, target="main")
	first = select(root, pr, merge, base, lambda _: {"workflow_runs": []})
	assert first.selection == "fresh" and first.proof
	jobs = _actions_jobs(f"Verified PR {first.proof} {merge}")
	merged: dict[str, Any] = {}
	api = _actions_api(run, jobs, merged)

	monkeypatch.setattr(ci_plan, "public_api", api)
	_verify_edit_route(root, merge, pull, monkeypatch)
	edit = replace(pr, edited=True)
	assert select(root, edit, merge, base, api).selection == "reuse"
	assert select(root, replace(edit, retargeted=True), merge, base, api).selection == "fresh"
	assert select(root, edit, merge, base, lambda _: {}).selection == "fresh"
	_assert_independent_groups(root, edit, merge, base, api, jobs, first.key)
	for stale in (
		replace(edit, number=8),
		replace(edit, target="next"),
		replace(edit, head=base),
		replace(edit, runtime="other"),
	):
		assert select(root, stale, merge, base, api).selection == "fresh"
	for conclusion in ("cancelled", "failure", None):
		run["conclusion"] = conclusion
		assert select(root, edit, merge, base, api).selection == "fresh"
	run["conclusion"] = "success"
	assert _git(root, "checkout", "--detach", base).returncode == 0
	assert _git(root, "merge", "--squash", head).returncode == 0
	assert (
		_git(
			root, "-c", "user.name=Test", "-c", "user.email=t@example.org", "commit", "-m", "squash"
		).returncode
		== 0
	)
	squash = _git(root, "rev-parse", "HEAD").stdout.strip()
	assert squash != head
	push = replace(context, event="push")
	assert select(root, push, squash, base, api).selection == "fresh"
	merged.update(pull, merged=True, merge_commit_sha=squash)
	plan = select(root, push, squash, base, api)
	assert plan.selection == "reuse" and plan.run == run["id"]
	assert plan.duration_ms == 60 * 1000
	(root / "README.md").write_text("# docs\n", encoding="utf-8")
	guide = _commit(root)
	assert select(root, push, guide, squash, api).selection == "fresh"
	(root / "app/main.py").write_text("answer = 43\n", encoding="utf-8")
	direct = _commit(root)
	merged["merge_commit_sha"] = direct
	assert select(root, push, direct, base, api).selection == "fresh"
	assert select(root, push, direct, squash, api).selection == "fresh"


@pytest.mark.parametrize("target", ["SKILL.md", "mixed", "rename", "link"])
def test_markdown_only_uses_both_regular_sides_of_the_git_diff(tmp_path: Path, target: str) -> None:
	root, guide, base = _baseline(tmp_path, migrated=False)
	guide.rename(root / "SKILL.md")
	if target == "mixed":
		(root / "app/main.py").write_text("answer = 43", encoding="utf-8")
	elif target == "rename":
		(root / "app/.gitkeep").rename(root / "app/main.md")
	elif target == "link":
		guide.symlink_to("SKILL.md")
	head = _commit(root)
	context = Context(REPOSITORY_NAME, PIN, "linux", "main", "pull_request", 7, head, "main")
	plan = select(root, context, head, base, lambda _: {})
	assert plan.selection == ("markdown" if target == "SKILL.md" else "fresh")
	assert (
		select(root, replace(context, event="push"), head, base, lambda _: {}).selection == "fresh"
	)
	assert (
		select(
			root, replace(context, event="workflow_dispatch"), head, base, lambda _: {}
		).selection
		== "fresh"
	)
