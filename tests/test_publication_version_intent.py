"""Version intent is independent of editable PR prose."""

from __future__ import annotations

import copy
import hashlib
import tomllib
from dataclasses import replace

import pytest
from publication_flow_fixture import BASE, BODY, CONFIG, NOTES, PR_HEAD, PROVIDER, SOURCE, GitHub
from test_publication_flow import _event, _publisher

from quality_gate.publishing.publication import PublicationError
from quality_gate.publishing.publication_flow import Publisher


@pytest.mark.parametrize(
	"body", [None, "", "## Release\n- No release: internal", "## Release\ninvalid"]
)
def test_version_increase_prepares_without_a_prose_declaration(body: object) -> None:
	api = GitHub()
	api.pull["body"] = body
	event = _event(api)
	api.pull["body"] = "edited after the original merge event"
	result = _publisher(api).prepare(7, event=event)
	assert result["status"] == "build-required"
	candidate = result["candidate"]
	assert isinstance(candidate, dict)
	version_schema = 2
	assert candidate["schema"] == version_schema
	assert candidate["base_sha"] == BASE
	assert candidate["base_version"] == "2.0.6"
	assert "body" not in candidate
	assert api.writes == []


def test_validation_reads_the_exact_integration_source() -> None:
	api = GitHub()
	api.pull["merged"] = False
	api.pull["body"] = None
	api.files[(PR_HEAD, ".release/version.toml")] = 'version = "99.0.0"\n'
	result = _publisher(api).prepare(
		7, event={"pull_request": copy.deepcopy(api.pull)}, validation_only=True
	)
	assert result == {"status": "validated", "version": "2.1.0", "release": True}
	assert (SOURCE, ".release/notes.md") in api.source_reads
	assert (PR_HEAD, ".release/version.toml") not in api.source_reads
	assert api.writes == []


def test_prose_mutation_does_not_invalidate_publication_or_completed_readback() -> None:
	api = GitHub()
	publisher = _publisher(api)
	candidate = publisher.prepare(7, event=_event(api))["candidate"]
	assert isinstance(candidate, dict)
	artifact_id = api.persist(candidate)
	api.build(candidate)
	api.pull["body"] = "## Release\n- No release: edited after build"
	assert publisher.publish(7, artifact_id)["status"] == "published"
	writes = list(api.writes)
	api.pull["body"] = None
	assert publisher.prepare(7, event=_event(api))["status"] == "already-complete"
	assert api.writes == writes


@pytest.mark.parametrize("strategy", ["merge", "squash", "rebase"])
def test_authorized_merge_strategies_bind_the_actual_predecessor(strategy: str) -> None:
	api = GitHub()
	if strategy == "squash":
		api.commits[SOURCE]["parents"] = [{"sha": BASE}]
	elif strategy == "rebase":
		middle = "f" * 40
		api.pull["commits"] = 2
		api.commits[SOURCE]["parents"] = [{"sha": middle}]
		api.commits[middle] = {"sha": middle, "parents": [{"sha": BASE}]}
	candidate = _publisher(api).prepare(7, event=_event(api))["candidate"]
	assert isinstance(candidate, dict)
	assert candidate["base_sha"] == BASE
	assert candidate["base_version"] == "2.0.6"


@pytest.mark.parametrize(
	"conflict,message",
	[
		("parents", "merge parents differ"),
		("unreachable", "predecessor is unresolved"),
		("count", "ambiguous rebased PR predecessor"),
	],
)
def test_unresolved_integration_graph_cannot_authorize_a_candidate(
	conflict: str, message: str
) -> None:
	api = GitHub()
	middle, foreign = "f" * 40, "9" * 40
	if conflict == "parents":
		api.commits[SOURCE]["parents"] = [{"sha": foreign}, {"sha": PR_HEAD}]
	else:
		api.pull["commits"] = 2 if conflict == "unreachable" else 3
		api.commits[SOURCE]["parents"] = [{"sha": middle}]
		api.commits[middle] = {
			"sha": middle,
			"parents": [{"sha": foreign if conflict == "unreachable" else BASE}],
		}
	with pytest.raises(PublicationError, match=message):
		_publisher(api).prepare(7, event=_event(api))
	assert api.artifacts == {}
	assert api.jobs == []
	assert api.writes == []


def test_validation_rejects_a_moving_base_instead_of_inventing_a_bump() -> None:
	api = GitHub()
	api.pull["merged"] = False
	event = _event(api)
	base = api.pull["base"]
	assert isinstance(base, dict)
	base["sha"] = "f" * 40
	with pytest.raises(PublicationError, match="base moved"):
		_publisher(api).prepare(7, event=event, validation_only=True)
	assert api.writes == []


@pytest.mark.parametrize("version", ["bad", "2.0.5", "2.3.0", "2.1.1"])
def test_invalid_or_non_next_versions_never_prepare(version: str) -> None:
	api = GitHub()
	api.files[(SOURCE, ".release/version.toml")] = f'version = "{version}"\n'
	with pytest.raises(PublicationError, match=r"version|increment"):
		_publisher(api).prepare(7, event=_event(api))
	assert api.writes == []


def test_open_release_validation_requires_source_notes() -> None:
	api = GitHub()
	api.pull["merged"] = False
	api.files[(SOURCE, ".release/notes.md")] = " \n"
	with pytest.raises(PublicationError, match="source release notes"):
		_publisher(api).prepare(7, event=_event(api), validation_only=True)
	assert api.writes == []


def test_direct_push_cannot_supply_a_merge_authorization() -> None:
	api = GitHub()
	with pytest.raises(PublicationError, match="original PR event"):
		_publisher(api).prepare(7, event={"ref": "refs/heads/main", "after": SOURCE})
	assert api.writes == []


def _retain_pending(api: GitHub, retained: str, candidate: dict[str, object]) -> None:
	if retained != "missing":
		api.artifact(
			"release-candidate-pr-6-99-1", {"candidate.json": b"invalid"}, "Unrelated job", []
		)
	if retained in {"legacy", "edited-legacy"}:
		api.persist(_legacy_candidate(api))
	elif retained == "current":
		api.persist(candidate)


@pytest.mark.parametrize("retained", ["current", "legacy", "missing", "invalid", "edited-legacy"])
def test_later_unchanged_merge_never_retries_or_replaces_a_failed_release(retained: str) -> None:
	later = "f" * 40

	class LaterGitHub(GitHub):
		def get(self, path: str) -> object:
			if path == "/pulls/8":
				return {
					**self.pull,
					"number": 8,
					"merge_commit_sha": later,
					"base": {"ref": "main", "sha": SOURCE, "repo": {"full_name": "o/r"}},
				}
			if path == f"/compare/{SOURCE}...{later}":
				return {"status": "ahead", "merge_base_commit": {"sha": SOURCE}}
			return super().get(path)

	api = LaterGitHub()
	publisher = _publisher(api)
	candidate = publisher.prepare(7, event=_event(api))["candidate"]
	assert isinstance(candidate, dict)
	_retain_pending(api, retained, candidate)
	api.commits[later] = {"sha": later, "parents": [{"sha": SOURCE}]}
	for (revision, path), content in list(api.files.items()):
		if revision == SOURCE:
			api.files[(later, path)] = content
	if retained != "legacy":
		api.pull["body"] = "edited after the failure"
	next_publisher = Publisher(api, replace(publisher.context, run_source_sha=later))
	event = {"action": "closed", "pull_request": api.get("/pulls/8")}
	if retained in {"current", "legacy"}:
		result = next_publisher.prepare(8, event=event)
		assert result == {"status": "no-release", "version": "2.1.0", "release": False}
		assert (later, ".release/notes.md") not in api.source_reads
	else:
		with pytest.raises(PublicationError, match="unauthorized/unresolved release state"):
			next_publisher.prepare(8, event=event)
	assert api.writes == []


def test_reordered_bump_runs_preserve_the_original_release_and_reject_a_foreign_envelope() -> None:
	later, later_head = "f" * 40, "9" * 40

	class TwoPullsGitHub(GitHub):
		def get(self, path: str) -> object:
			if path == "/pulls/8":
				return {
					**copy.deepcopy(self.pull),
					"number": 8,
					"merge_commit_sha": later,
					"head": {"sha": later_head},
					"base": {"ref": "main", "sha": SOURCE, "repo": {"full_name": "o/r"}},
				}
			return super().get(path)

	api = TwoPullsGitHub()
	publisher = _publisher(api)
	candidate = publisher.prepare(7, event=_event(api))["candidate"]
	assert isinstance(candidate, dict)
	artifact_id = api.persist(candidate)
	api.build(candidate)
	api.commits[later] = {"sha": later, "parents": [{"sha": SOURCE}, {"sha": later_head}]}
	for (revision, path), content in list(api.files.items()):
		if revision == SOURCE:
			api.files[(later, path)] = content
	api.files[(later, ".release/version.toml")] = 'version = "2.1.1"\n'
	next_publisher = Publisher(
		api, replace(publisher.context, run_source_sha=later, run_head_sha=later_head)
	)
	event = {"action": "closed", "pull_request": api.get("/pulls/8")}
	with pytest.raises(
		PublicationError, match="predecessor version differs from the published baseline"
	):
		next_publisher.prepare(8, event=event)
	assert api.writes == []
	assert publisher.publish(7, artifact_id)["status"] == "published"
	published = copy.deepcopy((api.tags, api.releases, api.uploads, api.writes))
	prepared = next_publisher.prepare(8, event=event)
	assert prepared["status"] == "build-required"
	assert prepared["source_sha"] == later
	assert isinstance(prepared["candidate"], dict)
	assert prepared["candidate"]["base_version"] == "2.1.0"
	assert prepared["candidate"]["version"] == "2.1.1"
	with pytest.raises(
		PublicationError, match="retained candidate conflicts with authorization or exact source"
	):
		next_publisher.publish(8, artifact_id)
	assert publisher.publish(7, artifact_id) == {
		"status": "already-complete",
		"source_sha": SOURCE,
		"version": "2.1.0",
	}
	assert (api.tags, api.releases, api.uploads, api.writes) == published


def _legacy_candidate(api: GitHub) -> dict[str, object]:
	return {
		"schema": 1,
		"repository": "o/r",
		"pr": 7,
		"source_sha": SOURCE,
		"base_sha": BASE,
		"merged_at": api.pull["merged_at"],
		"body": BODY,
		"version": "2.1.0",
		"notes": NOTES,
		"notes_sha256": hashlib.sha256(NOTES.encode()).hexdigest(),
		"provider_repository": "o/provider",
		"provider_sha": PROVIDER,
		"origin_run_id": 100,
		"origin_attempt": 1,
		"origin_run_head_sha": PR_HEAD,
		"config": tomllib.loads(CONFIG),
	}


def test_legacy_envelopes_keep_the_original_contract_through_publication_and_recovery() -> None:
	api = GitHub()
	candidate = _legacy_candidate(api)
	artifact_id = api.persist(candidate)
	api.build(candidate)
	publisher = _publisher(api)
	assert publisher.recover(7)["candidate"] == candidate
	api.pull["body"] = "edited historical declaration"
	with pytest.raises(PublicationError, match="restore original body"):
		publisher.publish(7, artifact_id)
	assert api.writes == []
	api.pull["body"] = BODY
	assert publisher.publish(7, artifact_id)["status"] == "published"
	api.archives.clear()
	api.artifacts.clear()
	assert publisher.recover(7)["status"] == "already-complete"
