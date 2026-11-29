"""Caller permission migrations preserve effective grants across supported YAML forms."""

from pathlib import Path

import pytest
from test_release_rollout import PROVIDER, PROVIDER_SHA

from quality_gate.consumer_rollout import update_workflow_references
from quality_gate.release_rollout import RolloutError


@pytest.mark.parametrize("quote", ["", "'", '"'])
@pytest.mark.parametrize("comment", ["", "  # Keep the caller override.\n"])
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_rollout_preserves_effective_permissions_with_quoted_keys_and_comments(
	tmp_path: Path, quote: str, comment: str, newline: str,
) -> None:
	from quality_gate.integrity_workflow_parser import _parse_workflow

	workflow = (
		"on:\n  pull_request:\n  push:\npermissions:\n  contents: read\n"
		f"jobs:\n  {quote}quality-gate{quote}:\n    {quote}permissions{quote}:\n"
		f"{comment}      {quote}contents{quote}: read\n{comment}"
		f"    uses: {PROVIDER}/.github/workflows/quality.yml@main\n"
		"    with:\n      runner-os: windows-latest\n"
		"  other:\n    permissions:\n      contents: none\n    runs-on: ubuntu-latest\n"
	).replace("\n", newline)
	updated = update_workflow_references(workflow, PROVIDER, PROVIDER_SHA, "5.0.1")
	path = tmp_path / "quality.yml"
	path.write_bytes(updated.encode("utf-8"))
	parsed = _parse_workflow(path, ".github/workflows/quality.yml")
	caller = next(job for job in parsed.jobs if job.id == "quality-gate")
	assert caller.permissions_declared
	assert dict(caller.permissions) == {"contents": "read", "pull-requests": "read"}
	assert len(caller.permissions) == 2
	assert dict(parsed.permissions) == {"contents": "read", "pull-requests": "read"}
	assert dict(next(job for job in parsed.jobs if job.id == "other").permissions) == {"contents": "none"}
	assert updated.count("# Keep the caller override.") == workflow.count("# Keep the caller override.")
	assert "runner-os: windows-latest" in updated
	assert update_workflow_references(updated, PROVIDER, PROVIDER_SHA, "5.0.1") == updated


@pytest.mark.parametrize("job_indent", [1, 4])
@pytest.mark.parametrize("override", [True, False])
def test_rollout_rejects_unverified_callers_with_unsupported_indentation(
	job_indent: int, override: bool,
) -> None:
	prefix = " " * job_indent
	properties = prefix + "  "
	permissions = f"{properties}permissions:\n{properties}  contents: read\n" if override else ""
	workflow = (
		"on:\n  pull_request:\n  push:\npermissions:\n  contents: read\n"
		f'jobs:\n{prefix}"quality-gate":\n{permissions}'
		f"{properties}uses: {PROVIDER}/.github/workflows/quality.yml@main\n"
	)
	with pytest.raises(RolloutError, match="caller layout is unsupported"):
		update_workflow_references(workflow, PROVIDER, PROVIDER_SHA, "5.0.1")


def test_rollout_rejects_partial_coverage_of_multiple_quality_callers() -> None:
	workflow = (
		"on:\n  pull_request:\n  push:\npermissions:\n  contents: read\n"
		f"jobs:\n  quality-gate:\n    uses: {PROVIDER}/.github/workflows/quality.yml@main\n"
		f'  "second":\n   permissions:\n     contents: read\n   uses: {PROVIDER}/.github/workflows/quality.yml@main\n'
	)
	with pytest.raises(RolloutError, match="caller layout is unsupported"):
		update_workflow_references(workflow, PROVIDER, PROVIDER_SHA, "5.0.1")


@pytest.mark.parametrize("level", ["workflow", "job"])
@pytest.mark.parametrize("children", [
	"    contents: read\n",
	"  contents: read\n    pull-requests: read\n",
	"  contents:\n    value: read\n",
	"  - contents: read\n",
	"  contents: read\n  contents: read\n",
	"  contents: read\npermissions:\n  contents: read\n",
	"\tcontents: read\n",
])
def test_consumer_rollout_rejects_unsupported_permission_children_before_writes(
	level: str, children: str,
) -> None:
	from test_consumer_rollout import _workflow_update
	from test_release_rollout import FakeGitHub

	from quality_gate.release_rollout import _update_rollout

	permissions = "permissions:\n" + children
	workflow = "on:\n  pull_request:\n  push:\n"
	if level == "workflow":
		workflow += permissions
	workflow += "jobs:\n  quality-gate:\n"
	if level == "job":
		workflow += "".join("    " + line for line in permissions.splitlines(keepends=True))
	workflow += f"    uses: {PROVIDER}/.github/workflows/quality.yml@main\n"
	client = FakeGitHub({".github/workflows/quality.yml": workflow})
	with pytest.raises(RolloutError, match="permissions"):
		_update_rollout(
			client, "TheTraitor0FJesus", "ARGUS_TG", "5.0.1", PROVIDER_SHA,
			lambda api, tree: _workflow_update(api, tree, "5.0.1", PROVIDER_SHA),
		)
	assert not client.mutations
