"""Static contracts for the reusable GitHub CI workflow."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

from quality_gate.core.contracts import parse_manifest
from quality_gate.core.release_contract import QUALITY_ONLY_ENGINE_MAJOR, supports_unified_inventory

EXPECTED_UPDATE_RULES = 2


REPOSITORY = Path(__file__).resolve().parents[1]
WORKFLOW = REPOSITORY / ".github" / "workflows" / "quality.yml"
DEPENDABOT = REPOSITORY / ".github" / "dependabot.yml"
FULL_SHA = re.compile(r"^[0-9a-f]{40}$")
EXPECTED_CI_CHECK_INVOCATIONS = 2


def _assert_provider_policy_contract(root: Path) -> None:
	manifest = parse_manifest((root / "quality-gate.toml").read_text(encoding="utf-8"))
	selected = manifest.policy_release
	assert supports_unified_inventory(selected)
	assert int(selected[1:].split(".")[0]) >= QUALITY_ONLY_ENGINE_MAJOR
	template = tomllib.loads((root / "templates/quality-gate.toml").read_text(encoding="utf-8"))
	version = tomllib.loads((root / ".release/version.toml").read_text(encoding="utf-8"))
	assert template["quality"]["policy_release"] == f"v{version['version']}"


def test_reusable_workflow_runs_the_pinned_release_and_complete_cli_contract() -> None:
	"""Verify CI bootstraps the manifest release and delegates to the public gate CLI."""

	workflow = (
		WORKFLOW.read_text(encoding="utf-8")
		+ "\n"
		+ (REPOSITORY / ".github/actions/prepare/action.yml").read_text(encoding="utf-8")
	)
	references = re.findall(r"^ +uses: +([^ ]+)", workflow, re.MULTILINE)
	publisher = tomllib.loads(
		(REPOSITORY / ".release" / "publisher.toml").read_text(encoding="utf-8")
	)

	assert references
	assert all(
		reference.startswith("./")
		or ("@" in reference and FULL_SHA.fullmatch(reference.rsplit("@", 1)[1]))
		for reference in references
	)
	assert "@main" not in workflow
	assert "fetch-depth: 0" in workflow
	assert "quality-gate sync --source" in workflow
	assert "release-tools.toml" in workflow
	assert "GITHUB_REPOSITORY" in workflow
	assert '["bootstrap"]["policy_release"]' in workflow
	bootstrap = workflow.split('if [[ "$policy_bootstrap" == "true" ]]; then', 1)[1].split(
		"else", 1
	)[0]
	assert bootstrap.index("pip install -r .release/requirements-runtime.txt") < bootstrap.index(
		"bootstrap-setup"
	)
	assert (
		'pip install --no-index --find-links "$QUALITY_GATE_RELEASE_DIR" "$QUALITY_GATE_WHEEL"'
		in workflow
	)
	assert "scripts/release_adapter.py bootstrap-setup" in workflow
	assert "scripts/release_adapter.py bootstrap-check" in workflow
	assert "quality_gate" in workflow
	assert "curl --fail --location" in workflow
	assert "github.workflow_sha" not in workflow
	assert "repository: ${{ job.workflow_repository }}" in workflow
	assert "ref: ${{ job.workflow_sha }}" in workflow
	assert "quality_gate/ci/ci_release.py" in workflow
	assert "quality-gate setup" in workflow
	assert "quality-gate check" in workflow
	assert '--base "$QUALITY_GATE_BASE"' in workflow
	assert '--head "$QUALITY_GATE_HEAD"' in workflow
	assert "QUALITY_GATE_RELEASE_URL" in workflow
	assert "QUALITY_GATE_RELEASE_DIR" in workflow
	assert "QUALITY_GATE_ARCHIVE" in workflow
	assert "--max-time 60" in workflow
	assert "--max-filesize 104857600" in workflow
	assert 'QUALITY_GATE_ASSET_NAME="quality-gate-${QUALITY_GATE_RELEASE}-Linux.zip"' in workflow
	assert '"${QUALITY_GATE_RELEASE_URL}/${QUALITY_GATE_ASSET_NAME}"' in workflow
	assert 'QUALITY_GATE_WHEEL="$(python .quality-gate-ci/quality_gate/ci/ci_release.py' in workflow
	assert "manifest_python.outputs.versions" in workflow
	assert 'default: "3.12"' not in workflow
	_assert_provider_policy_contract(REPOSITORY)
	assert all(item["path"] != "quality-gate.toml" for item in publisher["projections"])
	assert any(item["path"] == "templates/quality-gate.toml" for item in publisher["projections"])


def test_selected_policy_inventory_is_independent_of_product_version(tmp_path: Path) -> None:
	text = (REPOSITORY / "quality-gate.toml").read_text(encoding="utf-8")
	current = parse_manifest(text).policy_release
	text = text.replace(f'policy_release = "{current}"', 'policy_release = "v5.2.0"')
	(tmp_path / "quality-gate.toml").write_text(text, encoding="utf-8")
	(tmp_path / ".release").mkdir()
	(tmp_path / ".release/version.toml").write_text('version = "5.3.0"\n', encoding="utf-8")
	(tmp_path / "templates").mkdir()
	template = (REPOSITORY / "templates/quality-gate.toml").read_text(encoding="utf-8")
	old = tomllib.loads(template)["quality"]["policy_release"]
	(tmp_path / "templates/quality-gate.toml").write_text(
		template.replace(f'policy_release = "{old}"', 'policy_release = "v5.3.0"'), encoding="utf-8"
	)
	_assert_provider_policy_contract(tmp_path)
	(tmp_path / "quality-gate.toml").write_text(
		text.replace('policy_release = "v5.2.0"', 'policy_release = "v99.0.0"'), encoding="utf-8"
	)
	with pytest.raises(AssertionError):
		_assert_provider_policy_contract(tmp_path)


def test_workflow_bootstraps_before_reading_a_multicomponent_manifest(tmp_path: Path) -> None:
	"""Verify the portable bootstrap and multiline setup-python contract."""

	manifest_path = tmp_path / "quality-gate.toml"
	manifest_path.write_text(
		"""[quality]
policy_release = "v2.0.0"

[[python]]
name = "first"
python_version = "3.11"

[[python]]
name = "second"
python_version = "3.12"
""",
		encoding="utf-8",
	)
	manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
	versions = sorted({item["python_version"] for item in manifest["python"]})
	workflow = (
		WORKFLOW.read_text(encoding="utf-8")
		+ "\n"
		+ (REPOSITORY / ".github/actions/prepare/action.yml").read_text(encoding="utf-8")
	)
	bootstrap = workflow.index('python-version: "3.12"')
	read_manifest = workflow.index("Read declared Python versions")
	prepare_declared = workflow.index("manifest_python.outputs.versions")

	assert versions == ["3.11", "3.12"]
	assert bootstrap < read_manifest
	assert read_manifest < prepare_declared
	assert "shell: python" in workflow
	assert "python -c" in workflow
	assert "versions<<QUALITY_GATE_VERSIONS" in workflow
	assert "\\n" in workflow
	assert "inputs['python-version'] || steps.manifest_python.outputs.versions" in workflow


def test_reusable_workflow_rejects_non_linux_hosts_before_running_tools() -> None:
	from ruamel.yaml import YAML

	jobs = YAML(typ="safe").load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]
	for job in jobs.values():
		assert job["runs-on"] == "${{ inputs['runner-os'] || 'ubuntu-latest' }}"
		guard = job["steps"][0]
		assert guard["if"] == "runner.os != 'Linux' || runner.arch != 'X64'"
		assert "exit 1" in guard["run"]


def test_reusable_workflow_has_one_stable_job_and_detects_private_push_bypass() -> None:
	"""Verify CI triggers, bounds, and reports the private default-branch limitation."""

	workflow = (
		WORKFLOW.read_text(encoding="utf-8")
		+ "\n"
		+ (REPOSITORY / ".github/actions/prepare/action.yml").read_text(encoding="utf-8")
	)

	assert "workflow_call:" in workflow
	assert "pull_request:" in workflow
	assert "push:" in workflow
	assert "branches:" in workflow
	assert "- main" in workflow
	assert "name: Quality Gate" in workflow
	assert "github.event.repository.default_branch" in workflow
	assert "timeout-minutes: 50" in workflow
	assert (
		"group: quality-${{ github.workflow }}-${{ github.ref }}-"
		"${{ inputs['runner-os'] || 'ubuntu-latest' }}" in workflow
	)
	assert "cancel-in-progress: true" in workflow
	assert "Default-branch pushes are detection-only" in workflow
	assert "private GitHub Free repositories" in workflow


def test_provider_verification_budgets_fit_the_ci_job() -> None:
	"""Keep component and Gate deadlines nested below the CI job deadline."""
	manifest = tomllib.loads((REPOSITORY / "quality-gate.toml").read_text(encoding="utf-8"))
	defaults = manifest["repository"]["defaults"]
	from ruamel.yaml import YAML

	jobs = YAML(typ="safe").load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]
	job_timeout_minutes = min(
		jobs[name]["timeout-minutes"] for name in ("quality-checks", "pytest")
	)
	test_timeout = defaults["test_timeout_seconds"]
	component_timeout = manifest["python"][0]["timeout_seconds"]
	gate_timeout = defaults["gate_timeout_seconds"]

	assert 0 < test_timeout <= component_timeout < gate_timeout < job_timeout_minutes * 60


def test_dependabot_groups_monthly_version_updates_separately_from_security() -> None:
	"""Keep routine update volume bounded without grouping security fixes."""

	dependabot = DEPENDABOT.read_text(encoding="utf-8")

	assert "version: 2" in dependabot
	assert "package-ecosystem: github-actions" in dependabot
	assert 'directory: "/"' in dependabot
	entries = dependabot.split("  - package-ecosystem: ")[1:]
	assert entries
	for entry in entries:
		assert "interval: monthly" in entry
		assert "open-pull-requests-limit: 2" in entry
		assert "routine-updates:" in entry
		assert "update-types: [minor, patch]" in entry
		assert "major-updates:" in entry
		assert "update-types: [major]" in entry
		assert entry.count("applies-to: version-updates") == EXPECTED_UPDATE_RULES
	assert "ignore:" not in dependabot
	assert "applies-to: security-updates" not in dependabot
	assert "auto-merge" not in dependabot.casefold()


def test_ci_and_local_checks_use_one_cli_verdict_contract() -> None:
	"""Verify both CI event paths invoke the same complete CLI contract."""

	workflow = (
		WORKFLOW.read_text(encoding="utf-8")
		+ "\n"
		+ (REPOSITORY / ".github/actions/prepare/action.yml").read_text(encoding="utf-8")
	)

	assert workflow.count("quality-gate check") == EXPECTED_CI_CHECK_INVOCATIONS
	assert "quality-gate audit" not in workflow
	assert '--base "$QUALITY_GATE_BASE" --head "$QUALITY_GATE_HEAD"' in workflow
	assert 'quality-gate check --head "$GITHUB_SHA"' in workflow
	assert "quality-gate check --verbose" not in workflow
