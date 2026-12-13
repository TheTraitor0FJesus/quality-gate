"""Exercise the pinned planner with real Git trees and a controlled Actions API."""

from pathlib import Path
from typing import Any

import pytest
from cli_feature_support72 import REPOSITORY, _disposable_repository, _git

from quality_gate.contracts import Verdict

PIN = "a" * 40
REPOSITORY_NAME = "example/project"
PROVIDER = "TheTraitor0FJesus/quality-gate"
WORKFLOW = ".github/workflows/quality.yml"


def _commit(root: Path) -> str:
	assert _git(root, "add", ".").returncode == 0
	result = _git(
		root, "-c", "user.name=Test", "-c", "user.email=t@example.org", "commit", "-m", "fixture"
	)
	assert result.returncode == 0, result.stderr
	return _git(root, "rev-parse", "HEAD").stdout.strip()


def _baseline(tmp_path: Path, *, migrated: bool) -> tuple[Path, Path, str]:
	root = _disposable_repository(tmp_path, "python-tests")
	from quality_gate.contracts import load_manifest

	manifest = root / "quality-gate.toml"
	manifest.write_text(
		manifest.read_text(encoding="utf-8").replace(
			"v2.0.1", load_manifest(REPOSITORY).policy_release
		),
		encoding="utf-8",
	)
	template = (REPOSITORY / "templates/quality.yml").read_text(encoding="utf-8")
	if migrated:
		from quality_gate.consumer_workflow import update_document

		previous = template.replace("  workflow_dispatch:\n", "").replace(
			"<40-character-commit-sha>", "b" * 40
		)
		caller = update_document(previous, PROVIDER, PIN, "5.3.0")
	else:
		caller = template.replace("<40-character-commit-sha>", PIN)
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
	from quality_gate.ci_plan import Context, select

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
		"referenced_workflows": [{"path": f"{PROVIDER}/{WORKFLOW}@{PIN}", "sha": PIN}],
	}
	jobs: list[dict[str, Any]] = [
		{
			"name": f"Quality Gate / {name}",
			"status": "completed",
			"conclusion": "success",
			"run_id": 123,
			"started_at": "2026-01-01T00:00:00Z",
			"completed_at": "2026-01-01T00:01:00Z",
			"steps": [{"name": f"Fresh Python {full.key}", "conclusion": "success"}],
		}
		for name in ("Verify candidate", "Quality checks", "Full pytest", "Quality Gate")
	]

	def api(path: str) -> dict[str, object]:
		if path.endswith("/attempts/1/jobs"):
			return {"jobs": jobs, "total_count": len(jobs)}
		return {"workflow_runs": [run]}

	assert select(root, context, head, base, api).selection == "reuse"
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
	from quality_gate.ci_check import check_candidate

	monkeypatch.setenv("GITHUB_ACTIONS", "true")
	verdict = check_candidate(root, context, head, base, api, 123)
	assert verdict.exit_code == 0, verdict.results
	assert not (root / "temp/quality-gate-runtimes").exists()
	_assert_reused_python(verdict)
	(root / "app/main.py").write_text("answer = 42\n", encoding="utf-8")
	assert _git(root, "add", "app").returncode == 0
	changed = check_candidate(root, context, head, base, api, 123)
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
	from dataclasses import replace

	from quality_gate.adaptive import candidate_inputs
	from quality_gate.contracts import WebComponent, load_manifest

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
	from quality_gate.ci_plan import Context, select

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
