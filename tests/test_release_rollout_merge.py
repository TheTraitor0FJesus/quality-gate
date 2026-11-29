"""Existing PRs survive stale generated pins without losing user work."""

from typing import cast

import pytest
from test_release_rollout import FakeGitHub, PROVIDER, PROVIDER_SHA, NEXT_PROVIDER_SHA
from test_consumer_rollout import _branch_contents

from quality_gate.consumer_rollout import Consumer, _consumer_updates
from quality_gate.release_rollout import RolloutError, _commit_updates, _update_rollout


TEMPLATE = "skills/setup-repo/assets/quality-workflow.yml"
WORKFLOW = (
	"# User title\nname: Quality\non:\n  pull_request:\n  push:\n"
	"permissions:\n  contents: read\n"
	f"jobs:\n  quality:\n    uses: {PROVIDER}/.github/workflows/quality.yml@main\n"
	"    with:\n      runner-os: windows-latest\n"
)


def _fixture(monkeypatch):
	client = FakeGitHub(
		{
			"quality-gate.toml": '[quality]\npolicy_release = "v5.0.0"\n',
			".github/workflows/quality.yml": WORKFLOW,
			TEMPLATE: WORKFLOW,
			"README.md": "Original\n",
		}
	)
	target = Consumer("TheTraitor0FJesus", "ARGUS_TG", "quality-gate.toml", (TEMPLATE,))

	def rollout(sha=PROVIDER_SHA):
		return _update_rollout(
			client,
			target.owner,
			target.name,
			"5.0.1",
			sha,
			lambda api, tree: _consumer_updates(api, tree, target, PROVIDER, "5.0.1", sha),
		)

	ancestor = client.refs["main"]
	rollout()
	branch = cast(str, client.pull_requests[0]["head"])
	original_get = client.get

	def get(path):
		if path.startswith("/compare/"):
			return {"behind_by": 1, "merge_base_commit": {"sha": ancestor}}
		return original_get(path)

	monkeypatch.setattr(client, "get", get)
	return client, branch, rollout


def test_rollout_merges_conflicting_generated_template_and_user_edits(monkeypatch):
	client, branch, rollout = _fixture(monkeypatch)
	client.refs["main"] = _commit_updates(
		client,
		client.refs["main"],
		{
			TEMPLATE: WORKFLOW.replace("@main", "@" + "a" * 40).replace(
				"name: Quality", "name: Main quality"
			),
			"README.md": "New main documentation\n",
		},
		"5.0.1",
	)
	client.refs[branch] = _commit_updates(
		client,
		client.refs[branch],
		{
			TEMPLATE: _branch_contents(client)[TEMPLATE].replace("windows-latest", "windows-2025"),
			"user.txt": "Preserve PR work\n",
		},
		"5.0.1",
	)
	base, head = client.refs["main"], client.refs[branch]
	client.mutations.clear()
	assert rollout(NEXT_PROVIDER_SHA) == "updated pull request #1"
	files = _branch_contents(client)
	assert len(client.pull_requests) == 1
	assert "name: Main quality" in files[TEMPLATE]
	assert "windows-2025" in files[TEMPLATE]
	assert "@" + NEXT_PROVIDER_SHA in files[TEMPLATE]
	assert files["README.md"] == "New main documentation\n"
	assert files["user.txt"] == "Preserve PR work\n"
	assert client.refs["main"] == base
	commit = next(payload for _, path, payload in client.mutations if path == "/git/commits")
	assert commit["parents"] == [head, base]
	assert not any(
		path == "/merges" or payload.get("force") for _, path, payload in client.mutations
	)
	# The merge is now up to date; a duplicate release performs no writes.
	original_get = client.get
	monkeypatch.setattr(
		client,
		"get",
		lambda path: {"behind_by": 0} if path.startswith("/compare/") else original_get(path),
	)
	client.mutations.clear()
	rollout(NEXT_PROVIDER_SHA)
	assert not client.mutations


def test_rollout_preserves_branch_on_conflicting_user_edits(monkeypatch):
	client, branch, rollout = _fixture(monkeypatch)
	client.refs["main"] = _commit_updates(
		client, client.refs["main"], {"README.md": "Main edit\n"}, "5.0.1"
	)
	client.refs[branch] = _commit_updates(
		client, client.refs[branch], {"README.md": "PR edit\n"}, "5.0.1"
	)
	refs = dict(client.refs)
	client.mutations.clear()
	with pytest.raises(RolloutError, match="README.md.*branch preserved"):
		rollout()
	assert client.refs == refs
	assert not client.mutations


def test_rollout_preserves_unrelated_deletion_and_file_metadata(monkeypatch):
	client, branch, rollout = _fixture(monkeypatch)
	client.refs["main"] = _commit_updates(
		client,
		client.refs["main"],
		{},
		"5.0.1",
		tree_entries=[{"path": "README.md", "mode": "100644", "type": "blob", "sha": None}],
	)
	client.refs[branch] = _commit_updates(
		client, client.refs[branch], {"script.sh": "#!/bin/sh\n"}, "5.0.1"
	)
	original_get = client.get

	def get(path):
		response = original_get(path)
		if path.startswith("/git/trees/"):
			for entry in response["tree"]:
				if entry["path"] == "script.sh":
					entry["mode"] = "100755"
		return response

	monkeypatch.setattr(client, "get", get)
	client.mutations.clear()
	rollout()
	assert "README.md" not in _branch_contents(client)
	assert _branch_contents(client)["script.sh"] == "#!/bin/sh\n"
	entries = next(payload["tree"] for _, path, payload in client.mutations if path == "/git/trees")
	assert next(entry for entry in entries if entry["path"] == "script.sh")["mode"] == "100755"


@pytest.mark.parametrize("moving", ["main", "rollout"])
def test_rollout_rejects_branch_movement_before_publication(monkeypatch, moving):
	client, branch, rollout = _fixture(monkeypatch)
	client.refs["main"] = _commit_updates(
		client, client.refs["main"], {"README.md": "New main\n"}, "5.0.1"
	)
	chosen = "main" if moving == "main" else branch
	original_post = client.post

	def post(path, payload):
		response = original_post(path, payload)
		if path == "/git/commits":
			client.refs[chosen] = "f" * 40
		return response

	monkeypatch.setattr(client, "post", post)
	client.mutations.clear()
	with pytest.raises(RolloutError, match="changed during planning"):
		rollout()
	assert not any(
		path.startswith("/git/refs") or path.startswith("/pulls") for _, path, _ in client.mutations
	)
