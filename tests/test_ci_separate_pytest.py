"""The existing required check includes independent merge-candidate pytest evidence."""

import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = (
	"github.event_name == 'pull_request' && github.event.pull_request.base.ref "
	"== github.event.repository.default_branch"
)


def _job(name: str) -> str:
	workflow = (ROOT / ".github/workflows/quality.yml").read_text(encoding="utf-8")
	match = re.search(
		rf"^  {name}:\n(.*?)(?=^  [a-z][a-z_-]*:|\Z)", workflow, re.MULTILINE | re.DOTALL
	)
	assert match is not None, f"missing job {name}"
	return match[1]


def test_content_jobs_use_verified_merge_and_scan_its_reachable_range() -> None:
	for job in ("quality-checks", "pytest"):
		body = _job(job)
		assert "ref: ${{ github.sha }}" in body
		assert "needs: plan" in body
	quality = _job("quality-checks")
	assert quality.index("git diff-index --cached --quiet") < quality.index("bootstrap-check")
	assert "QUALITY_GATE_HEAD: ${{ github.sha }}" in _job("quality-checks")
	assert "BASE: ${{ github.event.pull_request.base.sha }}" in _job("plan")
	assert "Verify merge parents" in _job("plan")
	for job in ("plan", "quality-gate"):
		assert '--merge-sha "$GITHUB_SHA"' in _job(job)


def test_pytest_has_independent_setup_for_default_target_prs_and_manual_runs() -> None:
	job = _job("pytest")
	assert REQUIRED in job
	assert "github.event_name == 'workflow_dispatch'" in job
	for path in (".github/workflows/quality.yml", "templates/quality.yml"):
		assert "  workflow_dispatch:" in (ROOT / path).read_text(encoding="utf-8")
	assert "github.event_name == 'workflow_dispatch'" in _job("quality-checks")
	assert "github.event_name == 'workflow_dispatch'" in _job("quality-gate")
	assert "needs: plan" in job
	assert "./.quality-gate-ci/.github/actions/prepare" in job
	assert "ref: ${{ github.sha }}" in job
	assert "quality_gate.pytest_ci" in job
	assert "Verify merge parents" in job
	assert "Recheck current PR identity" in job
	assert "./.quality-gate-ci/.github/actions/prepare" in _job("quality-checks")
	assert "pytest_ci" not in _job("quality-checks")


@pytest.mark.parametrize(
	"path",
	[".github/workflows/quality.yml", ".github/workflows/parity.yml", "templates/quality.yml"],
)
def test_ci_callers_allow_builtin_token_pr_metadata_reads(path: str) -> None:
	workflow = (ROOT / path).read_text(encoding="utf-8")
	assert "permissions:\n  contents: read\n  pull-requests: read\n" in workflow


@pytest.mark.parametrize(
	("quality", "tests", "required", "passed"),
	[
		("success", "success", "true", True),
		("success", "failure", "true", False),
		("success", "cancelled", "true", False),
		("success", "skipped", "true", False),
		("failure", "success", "true", False),
		("cancelled", "success", "true", False),
		("skipped", "success", "true", False),
		("success", "skipped", "false", True),
	],
)
def test_required_gate_fails_closed_for_missing_or_failed_tests(
	quality: str,
	tests: str,
	required: str,
	passed: bool,
) -> None:
	job = _job("quality-gate")
	assert "name: Quality Gate" in job
	assert "needs: [plan, quality-checks, pytest]" in job
	assert "always()" in job
	assert REQUIRED in job
	assert "needs.pytest.result" in job
	assert "needs.quality-checks.result" in job
	job = job[job.index("      - name: Require complete quality and applicable test results") :]
	match = re.search(r"run: \|\n(.*)", job, re.DOTALL)
	assert match is not None
	script = textwrap.dedent(match[1])
	result = subprocess.run(
		[sys.executable, "-c", script],
		capture_output=True,
		timeout=10,
		check=False,
		env={
			**os.environ,
			"PLAN_RESULT": "success",
			"QUALITY_RESULT": quality,
			"TEST_RESULT": tests,
			"APPLICABLE": "true",
			"TESTS_REQUIRED": required,
			"SELECTION": "fresh",
			"TEST_SELECTION": "fresh",
		},
	)
	assert (result.returncode == 0) is passed, result.stderr


@pytest.mark.parametrize(
	"changed", ["state", "base_ref", "base_sha", "head_sha", "merge_commit_sha", "missing"]
)
def test_stale_or_incomplete_pr_identity_is_rejected(changed: str) -> None:
	from quality_gate.ci_candidate import validate_pull

	pull: dict[str, object] = {
		"state": "open",
		"merge_commit_sha": "merge",
		"base": {"ref": "main", "sha": "base"},
		"head": {"sha": "head"},
	}
	validate_pull(pull, "main", "base", "head", "merge")
	if changed == "state":
		pull["state"] = "closed"
	elif changed == "merge_commit_sha":
		pull[changed] = "changed"
	elif changed == "missing":
		pull = {}
	else:
		section, key = changed.split("_")
		details = pull[section]
		assert isinstance(details, dict)
		details[key] = "changed"
	with pytest.raises(ValueError, match="fresh complete check"):
		validate_pull(pull, "main", "base", "head", "merge")


@pytest.mark.parametrize("version", ["4.8.0", "4.9.0", "5.0.0"])
def test_parity_expectations_follow_executing_engine_not_the_policy_pin(version: str) -> None:
	from quality_gate.ci_parity import expected_statuses

	checks = expected_statuses(version)
	assert checks["python.component_1.ruff"] == "passed"
	assert checks["secrets.history"] == "failed"
	assert ("python.component_1.pytest" in checks) is (version != "5.0.0")
	assert ("python.component_1.coverage" in checks) is (version != "5.0.0")


def test_bootstrap_cli_keeps_snapshot_cleanup_under_gate_ownership(
	tmp_path: Path,
	monkeypatch: pytest.MonkeyPatch,
	capsys: pytest.CaptureFixture[str],
) -> None:
	from cli_feature_support72 import _disposable_repository, _git

	from quality_gate.contracts import load_manifest
	from quality_gate.distribution import PolicyCache, verify_release
	from scripts import release_adapter

	configured = os.environ.get("QUALITY_GATE_POLICY_ROOT")
	policy_root = (
		Path(configured) if configured else PolicyCache().select(load_manifest(ROOT).policy_release)
	)
	policy = verify_release(policy_root)
	cache_parent = tmp_path / "prepared-cache"
	PolicyCache(cache_parent / "quality-gate").sync(policy_root)
	cache_variable = "LOCALAPPDATA" if os.name == "nt" else "XDG_CACHE_HOME"
	monkeypatch.setenv(cache_variable, str(cache_parent))

	root = _disposable_repository(tmp_path, "valid")
	manifest = root / "quality-gate.toml"
	manifest.write_text(
		manifest.read_text(encoding="utf-8")
		.split("[[python]]")[0]
		.replace('["repository", "python"]', '["repository"]'),
		encoding="utf-8",
	)
	assert _git(root, "add", ".").returncode == 0
	monkeypatch.setattr(release_adapter, "_root", lambda: root)
	for key in ("GITHUB_EVENT_PATH", "GITHUB_BASE_REF", "GITHUB_SHA"):
		monkeypatch.delenv(key, raising=False)
	code = release_adapter.main(["bootstrap-check", "--policy-release", policy.version])
	output = capsys.readouterr().out
	assert code == 0, output


@pytest.mark.parametrize(
	("selection", "result", "passed"),
	[
		("reuse", "skipped", False),
		("reuse", "success", True),
		("markdown", "success", True),
		("fresh", "failure", False),
		("reuse", "cancelled", False),
		("", "success", False),
	],
)
def test_aggregate_requires_a_verified_selection(selection: str, result: str, passed: bool) -> None:
	job = _job("quality-gate")
	assert "needs.pytest.outputs.selection" in job
	assert "steps.decision.outputs.selection" in _job("pytest")
	assert "steps.decision.outputs.selection" in _job("quality-checks")
	assert "ci_plan.py" in _job("plan")
	script = textwrap.dedent(job.rsplit("run: |\n", 1)[1])
	process = subprocess.run(
		[sys.executable, "-c", script],
		env={
			**os.environ,
			"PLAN_RESULT": "success",
			"QUALITY_RESULT": "success",
			"TEST_RESULT": result,
			"APPLICABLE": "true",
			"TESTS_REQUIRED": "true",
			"SELECTION": selection,
			"TEST_SELECTION": selection,
			"GITHUB_EVENT_NAME": "push",
		},
		capture_output=True,
		timeout=10,
		check=False,
	)
	assert (process.returncode == 0) is passed


def test_aggregate_distinguishes_non_applicable_tests() -> None:
	script = textwrap.dedent(_job("quality-gate").rsplit("run: |\n", 1)[1])
	process = subprocess.run(
		[sys.executable, "-c", script],
		env={
			**os.environ,
			"PLAN_RESULT": "success",
			"QUALITY_RESULT": "success",
			"TEST_RESULT": "success",
			"TESTS_REQUIRED": "true",
			"APPLICABLE": "false",
			"SELECTION": "fresh",
			"TEST_SELECTION": "fresh",
		},
		capture_output=True,
		timeout=10,
		check=True,
	)
	assert b"not applicable" in process.stdout and b"executed" not in process.stdout


@pytest.mark.parametrize("command", ["quality_gate setup", "quality_gate.pytest_ci"])
def test_consumer_cannot_shadow_provider(tmp_path: Path, command: str) -> None:
	source = (
		_job("pytest")
		if "pytest_ci" in command
		else (ROOT / ".github/actions/prepare/action.yml").read_text(encoding="utf-8")
	)
	line = next(line for line in source.splitlines() if "PYTHONPATH=" in line and command in line)
	for parent, marker in ((tmp_path, "shadow"), (tmp_path / ".quality-gate-ci", "provider")):
		package = parent / "quality_gate"
		package.mkdir(parents=True)
		(package / "__init__.py").write_text("", encoding="utf-8")
		for module in ("__main__", "pytest_ci"):
			(package / f"{module}.py").write_text(f"print({marker!r})", encoding="utf-8")
	result = subprocess.run(
		["bash", "-ec", line],
		cwd=tmp_path,
		env={**os.environ, "GITHUB_WORKSPACE": str(tmp_path)},
		capture_output=True,
		timeout=10,
		check=True,
	)
	assert result.stdout.strip() == b"provider"


@pytest.mark.parametrize("original", ["provider", "template", "legacy", "absent"])
def test_concurrency_isolates_metadata_and_each_push(original: str) -> None:
	from quality_gate.consumer_workflow import update_document
	from quality_gate.workflow_yaml import workflow_document

	path = ".github/workflows/quality.yml" if original == "provider" else "templates/quality.yml"
	source = (ROOT / path).read_text(encoding="utf-8")
	if original in {"legacy", "absent"}:
		group = "concurrency:\n  group: quality-${{ github.ref }}\n  cancel-in-progress: true\n"
		source = re.sub(
			r"concurrency:.*?true\n", group if original == "legacy" else "", source, flags=re.S
		)
		source = update_document(source, "TheTraitor0FJesus/quality-gate", "a" * 40, "5.3.0")
	route = workflow_document(source)["concurrency"]
	assert route["cancel-in-progress"] is True
	assert "github.ref" in route["group"]
	assert route["group"].endswith(
		"-${{ (github.event_name != 'pull_request' || (github.event.action == 'edited' && "
		"!github.event.changes.base)) && github.run_id || 'candidate' }}"
	)


def test_push_requires_history_and_independent_tests() -> None:
	assert "github.event.before" in _job("plan")
	assert '--base "$QUALITY_GATE_BASE" --head "$QUALITY_GATE_HEAD"' in _job("quality-checks")
	for job in ("pytest", "quality-gate"):
		assert "github.event_name == 'push'" in _job(job)
	assert "QUALITY_GATE_BASE: ${{ needs.plan.outputs.base }}" in _job("quality-checks")


@pytest.mark.parametrize("change", ["edited", "group", "job", "paths", "paths-ignore"])
def test_adaptive_caller_rejects_lost_event_guarantees(tmp_path: Path, change: str) -> None:
	from dataclasses import replace

	from test_integrity import _manifest

	from quality_gate.integrity import workflow_result

	source = (
		(ROOT / "templates/quality.yml")
		.read_text(encoding="utf-8")
		.replace("<40-character-commit-sha>", "a" * 40)
	)
	path = tmp_path / ".github/workflows/quality-gate.yml"
	path.parent.mkdir(parents=True)
	path.write_text(source, encoding="utf-8")
	manifest = replace(_manifest(tmp_path), policy_release="v5.3.0")
	assert workflow_result(tmp_path, manifest).status.value == "passed"
	if change == "edited":
		source = source.replace(", edited", "")
	elif change in {"paths", "paths-ignore"}:
		from quality_gate.consumer_workflow import update_document

		source = source.replace("  push:", f"  push:\n    {change}: ['docs/**']")
		with pytest.raises(ValueError, match="push path filters"):
			update_document(source, "TheTraitor0FJesus/quality-gate", "a" * 40, "5.3.0")
	elif change == "group":
		source = source.replace("github.run_id", "github.ref")
	else:
		source = source.replace("    uses:", "    concurrency: other\n    uses:")
	path.write_text(source, encoding="utf-8")
	assert workflow_result(tmp_path, manifest).status.value == "failed"


def test_push_history_requires_known_tips_even_for_divergent_history(tmp_path: Path) -> None:
	from cli_feature_support72 import _git
	from test_ci_plan import _commit

	from quality_gate.workflow_yaml import workflow_document

	workflow = workflow_document(
		(ROOT / ".github/workflows/quality.yml").read_text(encoding="utf-8")
	)
	steps = workflow["jobs"]["plan"]["steps"]
	script = next(step["run"] for step in steps if step.get("id") == "range")
	assert _git(tmp_path, "init").returncode == 0
	file = tmp_path / "module.py"
	file.write_text("answer = 42", encoding="utf-8")
	base = _commit(tmp_path)
	file.write_text("answer = 43", encoding="utf-8")
	other = _commit(tmp_path)
	assert _git(tmp_path, "checkout", "--detach", base).returncode == 0
	file.write_text("answer = 44", encoding="utf-8")
	_commit(tmp_path)
	file.write_text("answer = 42", encoding="utf-8")
	head = _commit(tmp_path)
	output = tmp_path / "output"
	for before in ("", "0" * 40, other, base):
		result = subprocess.run(
			["bash", "-c", script],
			cwd=tmp_path,
			check=False,
			capture_output=True,
			env={
				**os.environ,
				"GITHUB_EVENT_NAME": "push",
				"GITHUB_SHA": head,
				"GITHUB_OUTPUT": str(output),
				"BEFORE": before,
			},
			timeout=10,
		)
		if before in {base, other}:
			assert result.returncode == 0
			assert output.read_text(encoding="utf-8") == f"base={before}\n"
			output.unlink()
		else:
			assert result.returncode != 0 and b"History incomplete" in result.stdout
			assert not output.exists()


def test_fresh_fallback_executes_required_pytest_and_propagates_failures() -> None:
	from quality_gate.workflow_yaml import workflow_document

	jobs = workflow_document((ROOT / ".github/workflows/quality.yml").read_text(encoding="utf-8"))[
		"jobs"
	]
	job = jobs["pytest"]
	assert (
		job["if"] == f"(github.event_name == 'push' || ({REQUIRED}) || "
		"(github.event_name == 'workflow_dispatch' && !inputs.parity))"
	)
	assert job["outputs"]["selection"] == "${{ steps.decision.outputs.selection }}"
	assert not job.get("continue-on-error")
	steps = job["steps"]
	decision = next(step for step in steps if step.get("id") == "decision")
	assert decision["env"]["CHECK_GROUP"] == "pytest" and "ci_plan.py" in decision["run"]
	run = next(step for step in steps if step["name"] == "Run independent full pytest")
	assert steps.index(decision) < steps.index(run)
	assert run["if"] == "steps.decision.outputs.selection == 'fresh'"
	assert not run.get("continue-on-error")
	assert "set -euo pipefail" in run["run"]
	branches = ("bootstrap", "consumer")
	assert run["run"].count("-m quality_gate.pytest_ci") == len(branches)
	assert "||" not in run["run"]
	assert jobs["quality-gate"]["if"].startswith("always()")


def test_adaptive_caller_filename_excludes_deployment_workflows(tmp_path: Path) -> None:
	from dataclasses import replace

	from test_integrity import _manifest

	from quality_gate.integrity import workflow_result

	source = (
		(ROOT / "templates/quality.yml")
		.read_text(encoding="utf-8")
		.replace("<40-character-commit-sha>", "a" * 40)
	)
	path = tmp_path / ".github/workflows/quality.yml"
	path.parent.mkdir(parents=True)
	path.write_text(source, encoding="utf-8")
	manifest = replace(_manifest(tmp_path), policy_release="v6.0.0")
	result = workflow_result(tmp_path, manifest)
	assert result.status.value == "failed"
	assert any(".github/workflows/quality-gate.yml" in item.message for item in result.findings)
	path.rename(path.with_name("quality-gate.yml"))
	deployment = source.replace(
		"  pull_request:\n    types: [opened, synchronize, reopened, edited]\n", ""
	)
	path.with_name("deploy.yml").write_text(
		deployment.replace("quality-gate:", "deploy-check:").replace(
			"name: Quality Gate", "name: Deploy"
		),
		encoding="utf-8",
	)
	result = workflow_result(tmp_path, manifest)
	assert result.status.value == "passed", result.findings
