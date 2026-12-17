"""Existing PRs survive stale generated pins without losing user work."""

import base64
from collections.abc import Callable, Mapping
from typing import cast

import pytest
from test_consumer_rollout import _branch_contents
from test_release_rollout import NEXT_PROVIDER_SHA, PROVIDER, PROVIDER_SHA, FakeGitHub

from quality_gate import consumer_rollout
from quality_gate.consumer_rollout import Consumer, _consumer_updates
from quality_gate.publishing.publication import PublicationError
from quality_gate.release_rollout import RolloutError, _commit_updates, _update_rollout
from quality_gate.release_rollout_merge import _merge_entry, _Overlay

TEMPLATE = "skills/setup-repo/assets/quality-workflow.yml"
WORKFLOW = (
	"# User title\nname: Quality\non:\n  pull_request:\n  push:\n"
	"permissions:\n  contents: read\n"
	f"jobs:\n  quality:\n    uses: {PROVIDER}/.github/workflows/quality.yml@main\n"
	"    with:\n      runner-os: ubuntu-latest\n"
)


@pytest.mark.parametrize("historic", ["unsupported-trigger", "missing-template"])
def test_rollout_accepts_repaired_historical_snapshot(
	monkeypatch: pytest.MonkeyPatch, historic: str
) -> None:
	files = {
		"quality-gate.toml": '[quality]\npolicy_release = "v5.0.0"\n',
		".github/workflows/quality.yml": WORKFLOW,
	}
	if historic == "unsupported-trigger":
		files[TEMPLATE] = WORKFLOW.replace(
			"on:\n  pull_request:\n  push:\n", "on: [pull_request, push]\n"
		)
	client = FakeGitHub(files)
	ancestor = client.refs["main"]
	base = _commit_updates(
		client,
		ancestor,
		{
			TEMPLATE: WORKFLOW,
			"main.txt": "Main work\n",
			"quality-gate.toml": '[quality]\n# Main comment\npolicy_release = "v5.0.0"\n',
		},
		"5.0.1",
	)
	head = _commit_updates(
		client,
		ancestor,
		{
			TEMPLATE: WORKFLOW.replace("@main", "@" + PROVIDER_SHA),
			"user.txt": "PR work\n",
			"quality-gate.toml": '[quality]\npolicy_release = "v5.0.0"\n# PR comment\n',
		},
		"5.0.1",
	)
	target = Consumer("TheTraitor0FJesus", "ARGUS_TG", "quality-gate.toml", (TEMPLATE,))

	branch = "quality-gate-rollout/old"
	client.refs["main"] = base
	client.refs[branch] = head
	client.post(
		"/pulls",
		{
			"head": branch,
			"base": "main",
			"title": "Old rollout",
			"body": (
				"<!-- quality-gate-rollout:target=TheTraitor0FJesus/ARGUS_TG -->\n"
				"<!-- quality-gate-rollout:release=v5.0.0 -->"
			),
		},
	)
	original_get = client.get
	monkeypatch.setattr(
		client,
		"get",
		lambda path: (
			{"behind_by": 1, "merge_base_commit": {"sha": ancestor}}
			if path.startswith("/compare/")
			else original_get(path)
		),
	)
	monkeypatch.setattr(consumer_rollout, "GitHubCLI", lambda *args, **kwargs: client)
	client.mutations.clear()
	assert (
		consumer_rollout._run_target(target.owner, target, "5.0.1", NEXT_PROVIDER_SHA, PROVIDER)
		== "updated pull request #1"
	)
	assert len(client.pull_requests) == 1
	assert client.refs["main"] == base
	merged = client.refs[branch]
	result = client.trees[client.commits[merged]]
	assert client.blobs[result["main.txt"]] == "Main work\n"
	assert client.blobs[result["user.txt"]] == "PR work\n"
	assert client.blobs[result["quality-gate.toml"]] == (
		'[quality]\n# Main comment\npolicy_release = "v5.0.1"\n# PR comment\n'
	)
	assert "@" + NEXT_PROVIDER_SHA in client.blobs[result[TEMPLATE]]
	assert _consumer_updates(client, result, target, PROVIDER, "5.0.1", NEXT_PROVIDER_SHA) == {}


def test_rollout_merges_binary_content_and_mode_independently(
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	client = FakeGitHub({})
	old_sha, new_sha = "a" * 40, "b" * 40
	binary = {old_sha: b"\x00\xffold", new_sha: b"\x00\xffnew"}
	reads = []

	def get(path: str) -> object:
		reads.append(path)
		return {
			"encoding": "base64",
			"content": base64.b64encode(binary[path.removeprefix("/git/blobs/")]).decode(),
		}

	monkeypatch.setattr(client, "get", get)
	entry = _merge_entry(
		"image.bin",
		("100644", "blob", old_sha),
		("100644", "blob", new_sha),
		("100755", "blob", old_sha),
		_Overlay(client),
	)
	assert entry == ("100755", "blob", new_sha)
	assert not reads


@pytest.mark.parametrize("snapshot", ["main", "rollout"])
@pytest.mark.parametrize("defect", ["unsupported-trigger", "missing-template"])
def test_rollout_rejects_incompatible_current_snapshot(
	monkeypatch: pytest.MonkeyPatch, snapshot: str, defect: str
) -> None:
	client, branch, _ = _fixture(monkeypatch)
	changed = "main" if snapshot == "main" else branch
	updates = {}
	entries: list[dict[str, object]] = []
	if defect == "missing-template":
		entries.append({"path": TEMPLATE, "mode": "100644", "type": "blob", "sha": None})
	else:
		updates[TEMPLATE] = WORKFLOW.replace(
			"on:\n  pull_request:\n  push:\n", "on: [pull_request, push]\n"
		)
	client.refs[changed] = _commit_updates(
		client, client.refs[changed], updates, "5.0.1", tree_entries=entries
	)
	monkeypatch.setattr(consumer_rollout, "GitHubCLI", lambda *args, **kwargs: client)
	target = Consumer("TheTraitor0FJesus", "ARGUS_TG", "quality-gate.toml", (TEMPLATE,))
	refs = dict(client.refs)
	client.mutations.clear()
	with pytest.raises(
		RolloutError, match=r"configured workflow file is missing|block-style pull_request"
	):
		consumer_rollout._run_target(target.owner, target, "5.0.1", NEXT_PROVIDER_SHA, PROVIDER)
	assert client.refs == refs
	assert not client.mutations


def test_rollout_propagates_historical_transport_failure(monkeypatch: pytest.MonkeyPatch) -> None:
	client, _, _ = _fixture(monkeypatch)
	ancestor_tree = client.trees[client.commits[client.refs["main"]]]
	old_workflow = ancestor_tree[TEMPLATE]
	client.refs["main"] = _commit_updates(
		client, client.refs["main"], {TEMPLATE: WORKFLOW + "# Main comment\n"}, "5.0.1"
	)
	original_get = client.get

	def get(path: str) -> object:
		if path == f"/git/blobs/{old_workflow}":
			raise PublicationError("historical blob unavailable")
		return original_get(path)

	monkeypatch.setattr(client, "get", get)
	monkeypatch.setattr(consumer_rollout, "GitHubCLI", lambda *args, **kwargs: client)
	target = Consumer("TheTraitor0FJesus", "ARGUS_TG", "quality-gate.toml", (TEMPLATE,))
	refs = dict(client.refs)
	client.mutations.clear()
	with pytest.raises(PublicationError, match="historical blob unavailable"):
		consumer_rollout._run_target(target.owner, target, "5.0.1", NEXT_PROVIDER_SHA, PROVIDER)
	assert client.refs == refs
	assert not client.mutations


def _fixture(monkeypatch: pytest.MonkeyPatch) -> tuple[FakeGitHub, str, Callable[..., str]]:
	client = FakeGitHub(
		{
			"quality-gate.toml": '[quality]\npolicy_release = "v5.0.0"\n',
			".github/workflows/quality.yml": WORKFLOW,
			TEMPLATE: WORKFLOW,
			"README.md": "Original\n",
		}
	)
	target = Consumer("TheTraitor0FJesus", "ARGUS_TG", "quality-gate.toml", (TEMPLATE,))

	def rollout(sha: str = PROVIDER_SHA) -> str:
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

	def get(path: str) -> object:
		if path.startswith("/compare/"):
			return {"behind_by": 1, "merge_base_commit": {"sha": ancestor}}
		return original_get(path)

	monkeypatch.setattr(client, "get", get)
	return client, branch, rollout


def test_rollout_merges_conflicting_generated_template_and_user_edits(
	monkeypatch: pytest.MonkeyPatch,
) -> None:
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
			TEMPLATE: _branch_contents(client)[TEMPLATE].replace("ubuntu-latest", "ubuntu-24.04"),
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
	assert "ubuntu-24.04" in files[TEMPLATE]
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


def test_rollout_preserves_branch_on_conflicting_user_edits(
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	client, branch, rollout = _fixture(monkeypatch)
	client.refs["main"] = _commit_updates(
		client, client.refs["main"], {"README.md": "Main edit\n"}, "5.0.1"
	)
	client.refs[branch] = _commit_updates(
		client, client.refs[branch], {"README.md": "PR edit\n"}, "5.0.1"
	)
	refs = dict(client.refs)
	client.mutations.clear()
	with pytest.raises(RolloutError, match=r"README.md.*branch preserved"):
		rollout()
	assert client.refs == refs
	assert not client.mutations


def test_rollout_preserves_unrelated_deletion_and_file_metadata(
	monkeypatch: pytest.MonkeyPatch,
) -> None:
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

	def get(path: str) -> object:
		response = original_get(path)
		if path.startswith("/git/trees/"):
			assert isinstance(response, dict)
			assert isinstance(response["tree"], list)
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
	assert isinstance(entries, list)
	assert next(entry for entry in entries if entry["path"] == "script.sh")["mode"] == "100755"


@pytest.mark.parametrize("moving", ["main", "rollout"])
def test_rollout_rejects_branch_movement_before_publication(
	monkeypatch: pytest.MonkeyPatch, moving: str
) -> None:
	client, branch, rollout = _fixture(monkeypatch)
	client.refs["main"] = _commit_updates(
		client, client.refs["main"], {"README.md": "New main\n"}, "5.0.1"
	)
	chosen = "main" if moving == "main" else branch
	original_post = client.post

	def post(path: str, payload: Mapping[str, object]) -> dict[str, object]:
		response = original_post(path, payload)
		if path == "/git/commits":
			client.refs[chosen] = "f" * 40
		return response

	monkeypatch.setattr(client, "post", post)
	client.mutations.clear()
	with pytest.raises(RolloutError, match="changed during planning"):
		rollout()
	assert not any(path.startswith(("/git/refs", "/pulls")) for _, path, _ in client.mutations)
