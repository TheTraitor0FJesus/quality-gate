"""Adaptive checking preserves candidate and environment identity."""

from pathlib import Path

import pytest
from cli_feature_support72 import REPOSITORY, _disposable_repository, _git

from quality_gate.core.contracts import Status, load_manifest
from quality_gate.environments.launcher import prepare
from quality_gate.execution import runner


def test_staged_documentation_reuses_only_verified_python(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
	for name in ("CI", "GITHUB_ACTIONS", "QUALITY_GATE_CI", "GITHUB_EVENT_PATH"):
		monkeypatch.delenv(name, raising=False)
	root = _disposable_repository(tmp_path, "python-tests")
	manifest = root / "quality-gate.toml"
	release = load_manifest(REPOSITORY).policy_release
	manifest.write_text(
		manifest.read_text(encoding="utf-8").replace("v2.0.1", release), encoding="utf-8"
	)
	module = root / "app/main.py"
	module.write_text("answer: int = 42\n", encoding="utf-8")
	doc = root / "docs/guide.md"
	doc.parent.mkdir()
	doc.write_text("# app Guide\n", encoding="utf-8")
	assert _git(root, "add", ".").returncode == 0
	prepared = prepare(root, create_runtimes=True)
	first = runner.check(root)
	assert first.exit_code == 0, capsys.readouterr()
	doc.write_text("# app Updated\n", encoding="utf-8")
	assert _git(root, "add", "docs").returncode == 0
	module.write_text('answer: int = "wrong"\n', encoding="utf-8")
	second = runner.check(root)
	assert second.exit_code == 0, capsys.readouterr()
	checks = {result.check_id: result for result in second.results}
	for name in ("ruff", "format", "mypy"):
		timing = checks[f"python.component_1.{name}"].telemetry
		assert timing and timing.disposition == "reused" and timing.original_operation_id
	for name in ("secrets.candidate", "repository.documentation.links", "repository.workflow"):
		timing = checks[name].telemetry
		assert timing and timing.disposition == "executed"
	progress = capsys.readouterr().err
	assert "python.component_1.mypy: passed; reused:" in progress
	assert "stages remaining" not in progress
	module.write_text("answer: int = 42\n", encoding="utf-8")
	metadata = next(
		prepared.runtimes[0].path.glob("lib/python*/site-packages/pytest-*.dist-info/METADATA")
	)
	original = metadata.read_bytes()
	try:
		metadata.write_bytes(original.replace(b"Version: ", b"Version: 999.", 1))
		stale = runner.check(root)
		assert stale.exit_code and any(
			r.check_id.endswith(".mypy") and r.status == Status.UNCHECKED for r in stale.results
		), stale.results
	finally:
		metadata.write_bytes(original)
	audit = runner.audit(root)
	assert audit.exit_code == 0, capsys.readouterr()
	for item in audit.results:
		if item.check_id.endswith((".ruff", ".format", ".mypy", ".audit")):
			assert item.telemetry and item.telemetry.disposition == "executed"
	module.write_text('answer: int = "wrong"\n', encoding="utf-8")
	assert _git(root, "add", "app").returncode == 0
	third = runner.check(root)
	assert any(r.check_id.endswith(".mypy") and r.status == Status.FAILED for r in third.results)


def test_combined_merge_breaks_typing_and_runs_all_declared_tests(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
	from test_ci_plan import _commit

	from quality_gate.pytest_ci import run_tests

	root = _disposable_repository(tmp_path, "python-tests")
	manifest = root / "quality-gate.toml"
	release = load_manifest(REPOSITORY).policy_release
	manifest.write_text(
		manifest.read_text(encoding="utf-8")
		.replace("v2.0.1", release)
		.replace('"tests", "tests/extra"', '"tests/test_app.py", "tests/extra"'),
		encoding="utf-8",
	)
	(root / ".gitignore").write_text("/temp/\n", encoding="utf-8")
	(root / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
	module = root / "app/main.py"
	module.write_text("answer: int = 42\n", encoding="utf-8")
	ancestor = _commit(root)
	assert _git(root, "switch", "-c", "topic").returncode == 0
	(root / "app/caller.py").write_text(
		"from main import answer\n\nvalue: int = answer\n", encoding="utf-8"
	)
	head = _commit(root)
	monkeypatch.setenv("GITHUB_ACTIONS", "true")
	prepare(root, create_runtimes=True)
	assert runner.check(root, base=ancestor, head=head).exit_code == 0, capsys.readouterr()
	assert _git(root, "switch", "--detach", ancestor).returncode == 0
	module.write_text('answer: str = "42"\n', encoding="utf-8")
	base = _commit(root)
	merge = _git(
		root, "-c", "user.name=Test", "-c", "user.email=t@example.org", "merge", "--no-edit", head
	)
	assert merge.returncode == 0, merge.stderr
	sha = _git(root, "rev-parse", "HEAD").stdout.strip()
	verdict = runner.check(root, base=base, head=sha)
	assert verdict.exit_code == 1, [
		(r.check_id, r.summary) for r in verdict.results if r.status == Status.UNCHECKED
	]
	assert any(r.check_id.endswith(".mypy") and r.status == Status.FAILED for r in verdict.results)
	assert any(
		r.check_id == "secrets.history" and r.status == Status.PASSED for r in verdict.results
	)
	tests = run_tests(prepare(root), tmp_path / "out", source_sha=sha)
	assert tests["source_sha"] == sha and tests["status"] == "passed", tests
	assert tests["components"][0]["totals"]["tests"] == len(("test_app", "test_extra"))


def _change(root: Path, change: str, guide: Path) -> Path:
	asset = root / "web/src/client.js"
	if change in {"web", "mixed"}:
		asset.write_text(f"export const value = {2 if change == 'web' else 3};\n", encoding="utf-8")
	if change == "mixed":
		(root / "app/main.py").write_text("answer: int = 1\n", encoding="utf-8")
	elif change == "test":
		(root / "tests/test_app.py").write_text(
			"def test_answer() -> None:\n\tassert True\n", encoding="utf-8"
		)
	elif change in {"config", "fixture", "unknown"}:
		path = {"fixture": "tests/example.md", "config": "config.toml", "unknown": "other"}[change]
		(root / path).write_text("# app\nvalue = 1\n", encoding="utf-8")
	elif change == "mode":
		guide.chmod(0o755)
	elif change == "rename":
		guide = guide.rename(root / "CHANGELOG.md")
	elif change == "delete":
		guide.unlink()
	return guide


def test_python_web_selection_matches_full_checks(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
	from test_ci_plan import PIN, REPOSITORY_NAME, _commit

	from quality_gate.ci.ci_plan import Context, select
	from quality_gate.pytest_ci import run_tests

	context = Context(REPOSITORY_NAME, PIN, "linux", "main")

	for name in ("CI", "GITHUB_ACTIONS", "QUALITY_GATE_CI", "GITHUB_EVENT_PATH"):
		monkeypatch.delenv(name, raising=False)
	root = _disposable_repository(tmp_path, "python-tests")
	manifest = root / "quality-gate.toml"
	manifest.write_text(
		manifest.read_text(encoding="utf-8")
		.replace("v2.0.1", load_manifest(REPOSITORY).policy_release)
		.replace('"repository", "python"', '"repository", "python", "web"')
		.replace('"tests", "tests/extra"', '"tests/test_app.py", "tests/extra"')
		+ '\n[[web]]\nname = "site"\nroot = "web"\njavascript = ["src/*.js"]\nexclude = []\n',
		encoding="utf-8",
	)
	(root / ".gitignore").write_text("/temp/\n", encoding="utf-8")
	asset = root / "web/src/client.js"
	asset.parent.mkdir(parents=True)
	asset.write_text("export const value = 1;\n", encoding="utf-8")
	guide = root / "README.md"
	guide.write_text("# app Guide\n", encoding="utf-8")
	(root / "app/main.py").write_text("answer: int = 0\n", encoding="utf-8")
	base = _commit(root)
	prepared = prepare(root, create_runtimes=True)
	first = runner.check(root)
	assert first.exit_code == 0, capsys.readouterr()
	for change in (
		"web",
		"mixed",
		"test",
		"config",
		"fixture",
		"unknown",
		"mode",
		"rename",
		"delete",
	):
		guide = _change(root, change, guide)
		sha = _commit(root)
		adaptive = runner.check(root)
		assert adaptive.exit_code == 0, (
			change,
			[
				(r.check_id, r.summary)
				for r in adaptive.results
				if r.status in (Status.FAILED, Status.UNCHECKED)
			],
		)
		checks = {r.check_id: r.telemetry for r in adaptive.results}
		web = checks["web.component_1.biome_lint"]
		mypy = checks["python.component_1.mypy"]
		assert web and web.disposition == "executed"
		assert mypy and mypy.disposition == ("reused" if change == "web" else "executed")
		if change != "web":
			assert (
				select(
					root, context, sha, base, lambda _: pytest.fail("unexpected baseline")
				).selection
				== "fresh"
			)
		with monkeypatch.context() as ci:
			ci.setenv("GITHUB_ACTIONS", "true")
			ci.setenv("GITHUB_EVENT_NAME", "workflow_dispatch")
			assert (
				select(root, context, sha, None, lambda _: pytest.fail("manual reuse")).selection
				== "fresh"
			)
			full = runner.check(root, head=sha)
			assert full.exit_code == 0, (
				change,
				[
					(r.check_id, r.summary)
					for r in full.results
					if r.status in (Status.FAILED, Status.UNCHECKED)
				],
			)
			fresh = next(r for r in full.results if r.check_id.endswith(".mypy"))
			assert fresh.telemetry and fresh.telemetry.disposition == "executed"
			assert {
				r.check_id: r.status
				for r in adaptive.results
				if r.check_id.startswith(("web.", "python."))
			} == {
				r.check_id: r.status
				for r in full.results
				if r.check_id.startswith(("web.", "python."))
			}
			result = run_tests(prepared, tmp_path / change, source_sha=sha)
			assert result["status"] == "passed" and result["components"][0]["totals"][
				"tests"
			] == len(("test_app", "test_extra")), result
		base = sha
