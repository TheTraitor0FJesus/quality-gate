"""Exercise structural workflow checks through repository integrity."""

from pathlib import Path

import pytest
from test_integrity import (
	PROVIDER_SHA,
	VALID_WORKFLOW,
	_image_release_fixture,
	_manifest,
	_repository_workflows,
	_shared_image_release,
)

from quality_gate.integrity import workflow_result


@pytest.mark.parametrize(
	("prefix", "reason"),
	[
		("name: duplicate\n", "duplicate keys"),
		("env: &env {}\n", "anchors"),
		("env: *env\n", "aliases"),
		("env: {<<: {VAR: value}}\n", "merge keys"),
		("env: {VAR: !!str value}\n", "explicit tags"),
		("env: {true: value}\n", "mapping keys"),
		("%YAML 1.1\n---\n", "YAML 1.2"),
		("env: [\n", "invalid"),
		("---\n{}\n---\n", "invalid"),
	],
)
def test_ordinary_workflow_requires_one_strict_document(
	tmp_path: Path, prefix: str, reason: str
) -> None:
	path = _repository_workflows(tmp_path) / "quality.yml"
	path.write_text(prefix + VALID_WORKFLOW, encoding="utf-8")
	result = workflow_result(tmp_path, _manifest(tmp_path))
	assert result.status.value == "unchecked"
	assert reason in result.findings[0].message


@pytest.mark.parametrize(
	"extra",
	[
		"      - {'uses': actions/checkout@main}\n",
		"  other:\n    'uses': owner/repo/.github/workflows/test.yml@main\n",
	],
)
def test_unpinned_structural_reference_is_reported(tmp_path: Path, extra: str) -> None:
	path = _repository_workflows(tmp_path) / "quality.yml"
	path.write_text(VALID_WORKFLOW + extra, encoding="utf-8")
	result = workflow_result(tmp_path, _manifest(tmp_path))
	assert result.status.value == "failed"
	assert any("not pinned" in finding.message for finding in result.findings)


def test_scripts_and_unrelated_scalars_are_not_references(tmp_path: Path) -> None:
	path = _repository_workflows(tmp_path) / "quality.yml"
	path.write_text(
		VALID_WORKFLOW
		+ "      - run: |\n          uses: actions/checkout@main\n"
		+ "        env:\n          uses: ignore\n"
		+ f"      - {{uses: actions/checkout@{PROVIDER_SHA}}}\n",
		encoding="utf-8",
	)
	result = workflow_result(tmp_path, _manifest(tmp_path))
	assert result.status.value == "passed", result.findings


@pytest.mark.parametrize(
	("original", "replacement", "reason"),
	[
		("timeout-minutes: 10", "timeout-minutes: '10'", "timeout-minutes"),
		("cancel-in-progress: true", "cancel-in-progress: 'true'", "cancel-in-progress"),
		("  push:", "  push:\n    'branches': [feature]", "default branch"),
		("    steps:", "    permissions: {'contents': 'write'}\n    steps:", "write-capable"),
	],
)
def test_structural_controls_cannot_be_bypassed(
	tmp_path: Path, original: str, replacement: str, reason: str
) -> None:
	path = _repository_workflows(tmp_path) / "quality.yml"
	path.write_text(VALID_WORKFLOW.replace(original, replacement), encoding="utf-8")
	result = workflow_result(tmp_path, _manifest(tmp_path))
	assert result.status.value != "passed"
	assert any(reason in finding.message for finding in result.findings)


@pytest.mark.parametrize(
	("original", "replacement"),
	[
		("    types: [closed]\n  workflow_dispatch:", "  workflow_dispatch:\n    types: [closed]"),
		("needs: [prepare, build-and-verify]", "needs: '[prepare, build-and-verify]'"),
	],
)
def test_release_requires_actual_pr_filter_and_direct_dependencies(
	tmp_path: Path, original: str, replacement: str
) -> None:
	text = _shared_image_release().replace(original, replacement)
	_image_release_fixture(tmp_path, workflow_text=text)
	result = workflow_result(tmp_path, _manifest(tmp_path))
	assert result.status.value != "passed"
	assert any(
		"write-capable" in finding.message or "needs" in finding.message
		for finding in result.findings
	)
