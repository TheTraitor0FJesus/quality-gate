"""Consumer workflow migration validates whole YAML documents before GitHub writes."""

from collections.abc import Mapping
from pathlib import Path

import pytest
from test_consumer_rollout import _branch_contents, _workflow_update
from test_release_rollout import PROVIDER, PROVIDER_SHA, FakeGitHub

from quality_gate import consumer_rollout
from quality_gate.consumer_rollout import (
	Consumer,
	_consumer_updates,
	load_consumers,
	update_workflow_references,
)
from quality_gate.core.workflow_yaml import workflow_document
from quality_gate.release_rollout import GitHub, RolloutError, _update_rollout

UNSUPPORTED_SYMLINK_EXIT = 3


@pytest.mark.parametrize(
	"trigger",
	[
		("on:\n  push:\n    branches: [main]\n    paths: ['app/**']\n  workflow_dispatch:\n"),
		"on: push\n",
		"on: [push, workflow_dispatch]\n",
	],
)
def test_deployment_caller_keeps_its_events_and_filters(trigger: str) -> None:
	workflow = (
		trigger + f"jobs:\n  quality:\n    uses: {PROVIDER}/.github/workflows/quality.yml@main\n"
	)
	updated = update_workflow_references(workflow, PROVIDER, PROVIDER_SHA, "5.0.1")
	before, after = workflow_document(workflow), workflow_document(updated)
	assert before["on"] == after["on"]
	assert after["jobs"]["quality"]["uses"].endswith("@" + PROVIDER_SHA)
	assert after["permissions"] == {"contents": "read", "pull-requests": "read"}
	assert update_workflow_references(updated, PROVIDER, PROVIDER_SHA, "5.0.1") == updated


@pytest.mark.parametrize(
	"layout", ["block", "job-flow", "on-flow", "push-flow", "concurrency-flow"]
)
@pytest.mark.parametrize("quote", ["", "'", '"'])
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_consumer_rollout_result_passes_real_workflow_integrity_or_refuses_writes(
	tmp_path: Path,
	layout: str,
	quote: str,
	newline: str,
) -> None:
	from test_integrity import _manifest

	from quality_gate.checks.integrity import workflow_result

	on = "on:\n  pull_request:\n  push:\n"
	concurrency = "concurrency:\n  group: quality-${{ github.ref }}\n  cancel-in-progress: true\n"
	uses = f"{PROVIDER}/.github/workflows/quality.yml@main"
	job = f"jobs:\n  {quote}quality-gate{quote}:\n    {quote}uses{quote}: {uses}\n"
	if layout == "job-flow":
		job = f"jobs:\n  {quote}quality-gate{quote}: {{{quote}uses{quote}: {uses}}}\n"
	elif layout == "on-flow":
		on = "on: {pull_request: null, push: null}\n"
	elif layout == "push-flow":
		on = "on:\n  pull_request:\n  push: {branches: [main]}\n"
	elif layout == "concurrency-flow":
		concurrency = "concurrency: {group: quality, cancel-in-progress: true}\n"
	client = FakeGitHub(
		{
			"quality-gate.toml": '[quality]\npolicy_release = "v5.0.0"\n',
			".github/workflows/quality.yml": (
				on + concurrency + "permissions: {contents: read}\n" + job
			).replace("\n", newline),
		}
	)
	target = Consumer("TheTraitor0FJesus", "ARGUS_TG", "quality-gate.toml", ())

	def update(api: GitHub, tree: Mapping[str, str]) -> dict[str, str]:
		return _consumer_updates(api, tree, target, PROVIDER, "5.0.1", PROVIDER_SHA)

	if layout != "block":
		with pytest.raises(RolloutError, match="unsupported by integrity"):
			_update_rollout(client, target.owner, target.name, "5.0.1", PROVIDER_SHA, update)
		assert not client.mutations
		return
	_update_rollout(client, target.owner, target.name, "5.0.1", PROVIDER_SHA, update)
	for path, content in _branch_contents(client).items():
		if path.endswith(".yml"):
			destination = tmp_path / path
			destination.parent.mkdir(parents=True, exist_ok=True)
			destination.write_text(content, encoding="utf-8")
	result = workflow_result(tmp_path, _manifest(tmp_path))
	assert result.status.value == "passed", result


@pytest.mark.parametrize("quote", ["'", '"'])
@pytest.mark.parametrize("flow", [False, True])
@pytest.mark.parametrize("additional", [False, True])
def test_consumer_rollout_discovers_all_callers_before_switching_policy(
	quote: str,
	flow: bool,
	additional: bool,
) -> None:
	first = (
		f"on:\n  pull_request:\njobs:\n  quality:\n    uses: "
		f"{PROVIDER}/.github/workflows/quality.yml@main\n"
	)
	uses = f"{quote}uses{quote}: {PROVIDER}/.github/workflows/quality.yml@main"
	second = "on:\n  pull_request:\njobs:\n  quality: " + (
		"{" + uses + ", permissions: {contents: read}}\n"
		if flow
		else "\n    " + uses + "\n    permissions: {contents: read}\n"
	)
	path = "templates/quality.yml" if additional else ".github/workflows/second.yml"
	files = {
		"quality-gate.toml": '[quality]\npolicy_release = "v5.0.0"\n',
		".github/workflows/first.yml": first,
		path: second,
		".github/workflows/unrelated.yml": (
			"on: push\njobs: {other: {uses: elsewhere/repo/.github/workflows/ci.yml@main}}\n"
		)
		+ f"# uses: {PROVIDER}/.github/workflows/quality.yml@main\n",
	}
	client = FakeGitHub(files)
	target = Consumer(
		"TheTraitor0FJesus", "ARGUS_TG", "quality-gate.toml", (path,) if additional else ()
	)

	def update(api: GitHub, tree: Mapping[str, str]) -> dict[str, str]:
		return _consumer_updates(api, tree, target, PROVIDER, "5.0.1", PROVIDER_SHA)

	if flow:
		with pytest.raises(RolloutError, match="unsupported by integrity"):
			_update_rollout(client, target.owner, target.name, "5.0.1", PROVIDER_SHA, update)
		assert not client.mutations
		return
	assert (
		_update_rollout(client, target.owner, target.name, "5.0.1", PROVIDER_SHA, update)
		== "created pull request #1"
	)
	updated = _branch_contents(client)
	assert 'policy_release = "v5.0.1"' in updated["quality-gate.toml"]
	assert updated[".github/workflows/unrelated.yml"] == files[".github/workflows/unrelated.yml"]
	for caller in (".github/workflows/first.yml", path):
		document = workflow_document(updated[caller])
		job = document["jobs"]["quality"]
		assert job["uses"] == f"{PROVIDER}/.github/workflows/quality.yml@{PROVIDER_SHA}"
		assert job.get("permissions", document["permissions"]) == {
			"contents": "read",
			"pull-requests": "read",
		}
		assert "edited" in document["on"]["pull_request"]["types"]
		assert "workflow_dispatch" not in document["on"]
	client.mutations.clear()
	_update_rollout(client, target.owner, target.name, "5.0.1", PROVIDER_SHA, update)
	assert not client.mutations


@pytest.mark.parametrize(
	"second",
	[
		(
			f'jobs:\n  quality:\n    "uses": '
			f'"{PROVIDER}/.github/workflows/quality.yml@${{{{ vars.SHA }}}}"\n'
		),
		(
			f'jobs:\n  quality:\n    "uses": {PROVIDER}/.github/workflows/quality.yml@main\n'
			f'    "uses": elsewhere/repo/.github/workflows/ci.yml@main\n'
		),
		"jobs: &jobs {other: {runs-on: ubuntu-latest}}\n",
		"jobs: {other: [unsupported]}\n",
		"jobs: {quality: {uses: null}}\n",
		f"jobs:\n  quality:\n    Uses: {PROVIDER}/.github/workflows/quality.yml@main\n",
	],
)
def test_consumer_rollout_cannot_skip_unclassifiable_workflow_before_writes(second: str) -> None:
	client = FakeGitHub(
		{
			"quality-gate.toml": '[quality]\npolicy_release = "v5.0.0"\n',
			".github/workflows/first.yml": (
				f"on:\n  pull_request:\njobs:\n  quality:\n    uses: "
				f"{PROVIDER}/.github/workflows/quality.yml@main\n"
			),
			".github/workflows/second.yml": second,
		}
	)
	target = Consumer("TheTraitor0FJesus", "ARGUS_TG", "quality-gate.toml", ())
	with pytest.raises(RolloutError):
		_update_rollout(
			client,
			target.owner,
			target.name,
			"5.0.1",
			PROVIDER_SHA,
			lambda api, tree: _consumer_updates(api, tree, target, PROVIDER, "5.0.1", PROVIDER_SHA),
		)
	assert not client.mutations


@pytest.mark.parametrize("quote", ["", "'", '"'])
@pytest.mark.parametrize("indent", [1, 2, 4])
@pytest.mark.parametrize("flow", [False, True])
@pytest.mark.parametrize("after_jobs", [False, True])
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_consumer_rollout_preserves_whole_document_semantics(
	quote: str,
	indent: int,
	flow: bool,
	after_jobs: bool,
	newline: str,
) -> None:
	prefix = " " * indent
	permissions = (
		"permissions: {contents: read}\n" if flow else f"permissions:\n{prefix}contents: read\n"
	)
	jobs = (
		f"jobs:\n{prefix}{quote}quality-gate{quote}:\n"
		f"{prefix * 2}{quote}permissions{quote}:\n"
		f"  # Keep caller grants.\n{prefix * 3}contents: read\n"
		f"{prefix * 2}uses: {PROVIDER}/.github/workflows/quality.yml@main"
		" # Keep workflow comment.\n"
		f"{prefix * 2}with: {{runner-os: ubuntu-latest}}\n"
		f"{prefix}second:\n{prefix * 2}uses: {PROVIDER}/.github/workflows/quality.yml@main\n"
		f"{prefix}other:\n{prefix * 2}permissions: {{contents: none}}\n"
		f"{prefix * 2}runs-on: ubuntu-latest\n"
	)
	workflow = (
		"on:\n  pull_request:\n    branches: [main]\n  push:\n"
		+ (jobs + permissions if after_jobs else permissions + jobs)
	).replace("\n", newline)
	before = workflow_document(workflow)
	updated = update_workflow_references(workflow, PROVIDER, PROVIDER_SHA, "5.0.1")
	after = workflow_document(updated)
	assert after["on"]["pull_request"]["branches"] == ["main"]
	assert after["on"]["pull_request"]["types"] == ["opened", "synchronize", "reopened", "edited"]
	assert dict(after["permissions"]) == {"contents": "read", "pull-requests": "read"}
	for name in ("quality-gate", "second"):
		job = after["jobs"][name]
		assert job["uses"] == f"{PROVIDER}/.github/workflows/quality.yml@{PROVIDER_SHA}"
		assert dict(job.get("permissions", after["permissions"])) == {
			"contents": "read",
			"pull-requests": "read",
		}
	assert after["jobs"]["other"] == before["jobs"]["other"]
	assert after["jobs"]["quality-gate"]["with"] == before["jobs"]["quality-gate"]["with"]
	assert "# Keep caller grants." in updated
	assert "# Keep workflow comment." in updated
	assert update_workflow_references(updated, PROVIDER, PROVIDER_SHA, "5.0.1") == updated
	if newline == "\r\n":
		assert "\n" not in updated.replace("\r\n", "")
		assert "\r\r" not in updated


@pytest.mark.parametrize(
	"permissions", ["", "permissions: {}\n", "permissions:\n  contents: read\n"]
)
def test_consumer_rollout_accepts_missing_or_empty_permission_mapping(permissions: str) -> None:
	workflow = (
		f"on:\n  pull_request:\n{permissions}jobs:\n  quality:\n "
		f"   uses: {PROVIDER}/.github/workflows/quality.yml@main\n"
	)
	updated = update_workflow_references(workflow, PROVIDER, PROVIDER_SHA, "5.0.1")
	assert workflow_document(updated)["permissions"]["pull-requests"] == "read"


@pytest.mark.parametrize(
	"extra",
	[
		("permissions:\n  contents: read\npermissions: {contents: read}\n"),
		"permissions: {contents: read, contents: read}\n",
		"permissions:\n  contents:\n    value: read\n",
		"permissions: [{contents: read}]\n",
		"permissions: &grants {contents: read}\n",
		"permissions: {<<: {contents: read}}\n",
		"permissions: !custom {contents: read}\n",
		"permissions: !!python/object/apply:os.system ['echo unsafe']\n",
		"permissions: {contents: write}\n",
		"permissions: null\n",
	],
)
@pytest.mark.parametrize("level", ["workflow", "job"])
def test_consumer_rollout_rejects_ambiguous_document_before_writes(extra: str, level: str) -> None:
	workflow = "on:\n  pull_request:\n"
	if level == "workflow":
		workflow += extra
	workflow += "jobs:\n  quality:\n"
	if level == "job":
		workflow += "".join("    " + line for line in extra.splitlines(keepends=True))
	workflow += f"    uses: {PROVIDER}/.github/workflows/quality.yml@main\n"
	client = FakeGitHub({".github/workflows/quality.yml": workflow})
	with pytest.raises(RolloutError):
		_update_rollout(
			client,
			"TheTraitor0FJesus",
			"ARGUS_TG",
			"5.0.1",
			PROVIDER_SHA,
			lambda api, tree: _workflow_update(api, tree, "5.0.1", PROVIDER_SHA),
		)
	assert not client.mutations


@pytest.mark.parametrize(
	"extra",
	[
		"permissions: &grants {contents: read}\nother: *grants\n",
		"jobs:\n  same: {}\n  same: {}\n",
		"%YAML 1.1\n---\non: [pull_request]\n",
	],
)
def test_consumer_rollout_rejects_unsafe_or_ambiguous_yaml(extra: str) -> None:
	with pytest.raises(RolloutError):
		update_workflow_references(extra, PROVIDER, PROVIDER_SHA, "5.0.1")


@pytest.mark.parametrize(
	("permissions", "message"),
	[
		(
			"permissions: {contents: read, contents: none}\n",
			"workflow YAML is invalid or has duplicate keys",
		),
		(
			"permissions:\n    contents: read\n",
			"workflow permissions layout is unsupported by integrity",
		),
	],
)
def test_integrity_rejects_duplicate_keys_and_unsupported_permission_layout(
	tmp_path: Path, permissions: str, message: str
) -> None:
	from quality_gate.checks.integrity_workflow_parser import _parse_workflow

	path = tmp_path / "quality.yml"
	path.write_text(
		f"on:\n  pull_request:\n{permissions}"
		f"jobs:\n  quality:\n    uses: {PROVIDER}/.github/workflows/quality.yml@main\n",
		encoding="utf-8",
	)
	with pytest.raises(ValueError, match=message):
		_parse_workflow(path, ".github/workflows/quality.yml")


def test_consumer_rollout_matches_independent_yaml_parser_when_available() -> None:
	import json
	import subprocess
	import sys

	workflow = (
		"on:\n  pull_request:\n"
		f"jobs:\n  quality:\n    uses: {PROVIDER}/.github/workflows/quality.yml@main\n"
		"    permissions:\n        contents: read\n"
		"permissions: {contents: read}\n"
	)
	updated = update_workflow_references(workflow, PROVIDER, PROVIDER_SHA, "5.0.1")
	# The optional independent parser uses the host interpreter, outside the Gate runtime.
	completed = subprocess.run(
		[
			sys.__dict__["_base_executable"],
			"-c",
			"import importlib.util,sys,json; "
			"sys.exit(3) if importlib.util.find_spec('yaml') is None else None; "
			"import yaml; print(json.dumps(yaml.load(sys.stdin.read(), Loader=yaml.BaseLoader)))",
		],
		input=updated,
		text=True,
		capture_output=True,
		check=False,
		timeout=15,
	)
	if completed.returncode == UNSUPPORTED_SYMLINK_EXIT:
		pytest.skip("independent PyYAML parser is not installed in the host interpreter")
	assert completed.returncode == 0, completed.stderr
	parsed = json.loads(completed.stdout)
	assert parsed["on"]["pull_request"]["types"][-1] == "edited"
	assert parsed["permissions"] == {"contents": "read", "pull-requests": "read"}
	assert parsed["jobs"]["quality"]["permissions"] == parsed["permissions"]
	assert update_workflow_references(updated, PROVIDER, PROVIDER_SHA, "5.0.1") == updated


@pytest.mark.parametrize("version,manual", [("5.2.0", False), ("5.3.0", True)])
def test_dispatch_requires_a_full_workflow_pair(version: str, manual: bool) -> None:
	source = (
		"on:\n  pull_request:\n  push:\njobs:\n  quality:\n"
		f"    uses: {PROVIDER}/.github/workflows/quality.yml@main\n"
	)
	updated = update_workflow_references(source, PROVIDER, PROVIDER_SHA, version)
	assert ("workflow_dispatch" in workflow_document(updated)["on"]) is manual


def test_private_evidence_grant_is_scoped_to_the_calling_job() -> None:
	source = (
		"on:\n  pull_request:\n  push:\njobs:\n  quality:\n"
		f"    uses: {PROVIDER}/.github/workflows/quality.yml@main\n"
		"  extra:\n    name: Extra\n    runs-on: ubuntu-latest\n"
	)
	document = workflow_document(
		update_workflow_references(source, PROVIDER, PROVIDER_SHA, "6.0.0")
	)
	assert document["jobs"]["quality"]["permissions"] == {
		"contents": "read",
		"pull-requests": "read",
		"actions": "read",
	}
	assert "actions" not in document["permissions"]
	assert "permissions" not in document["jobs"]["extra"]


@pytest.mark.parametrize("runner", ["windows-latest", "Windows-2025", "macos-latest"])
def test_rollout_rejects_native_non_linux_runners(runner: str) -> None:
	workflow = (
		"on:\n  pull_request:\n  push:\njobs:\n  quality-gate:\n"
		f"    uses: {PROVIDER}/.github/workflows/quality.yml@main\n"
		f"    with:\n      runner-os: {runner}\n"
	)
	with pytest.raises(RolloutError, match="Linux"):
		update_workflow_references(workflow, PROVIDER, PROVIDER_SHA, "5.3.0")


def test_adaptive_rollout_rejects_misnamed_pr_caller_only() -> None:
	_, consumers = load_consumers(Path(".github/quality-gate-consumers.json"))
	target = next(consumer for consumer in consumers if consumer.name == "skills")
	call = f"jobs:\n  gate:\n    uses: {PROVIDER}/.github/workflows/quality.yml@main\n"
	pr = "on:\n  pull_request:\n  push:\n" + call
	files = {
		"quality-gate.toml": '[quality]\npolicy_release = "v5.2.0"\n',
		".github/workflows/ci.yml": pr,
		".github/workflows/deploy.yml": "on:\n  push:\n  workflow_dispatch:\n" + call,
		target.additional_workflow_files[0]: pr,
	}

	def updates() -> dict[str, str]:
		client = FakeGitHub(files)
		tree = client.trees[client.commits[client.refs["main"]]]
		return consumer_rollout._consumer_updates(
			client, tree, target, PROVIDER, "6.0.0", PROVIDER_SHA
		)

	with pytest.raises(RolloutError, match=r"ci\.yml: .*quality-gate\.yml"):
		updates()
	files[".github/workflows/quality-gate.yml"] = files.pop(".github/workflows/ci.yml")
	assert set(updates()) == set(files)
