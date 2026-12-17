from __future__ import annotations

import copy

import pytest
from publication_flow_fixture import BASE, NOTES, PR_HEAD, PROVIDER, SOURCE, GitHub
from test_publication_flow import (
	_candidate_from_artifact,
	_event,
	_open_dependabot_event,
	_publisher,
	_ready,
)

from quality_gate.publishing.publication import PublicationError
from quality_gate.publishing.publication_flow import Context, Publisher


def test_post_merge_no_release_ignores_old_patch_notes() -> None:
	api = GitHub()
	api.pull["body"] = "## Release\n- No release: Только инструкции.\n"
	api.files[(SOURCE, ".release/version.toml")] = 'version = "2.0.6"\n'
	api.files[(SOURCE, ".release/notes.md")] = "Impact: PATCH\nVersion: 2.0.6\n"
	result = _publisher(api).prepare(7, event=_event(api))
	assert result["status"] == "no-release"
	assert "candidate" not in result
	assert api.writes == []


@pytest.mark.parametrize(
	"author",
	[
		{"login": "dependabot[bot]", "type": "Bot"},
		{"login": "dependabot[bot]", "type": "User"},
		{"login": "human", "type": "User"},
	],
)
@pytest.mark.parametrize(
	"body",
	[
		None,
		"",
		"## Release\n- Version: invalid",
		"## Release\n- No release: first\n## Release\n- No release: second",
	],
)
def test_unchanged_version_needs_no_declaration_or_workflow_only_exception(
	author: dict[str, str], body: str | None
) -> None:
	api = GitHub()
	event = _open_dependabot_event(api, [{"filename": "src/app.py"}])
	api.pull["user"] = author
	api.pull["body"] = body
	event["pull_request"] = copy.deepcopy(api.pull)
	result = _publisher(api).prepare(7, event=event, validation_only=True)
	assert result == {"status": "validated", "version": "2.0.6", "release": False}
	assert api.pull_file_pages == []
	assert (SOURCE, ".release/notes.md") not in api.source_reads
	assert api.writes == []


def test_stale_event_head_cannot_validate_another_integration() -> None:
	api = GitHub()
	event = _open_dependabot_event(api, [{"filename": "src/app.py"}])
	pull = event["pull_request"]
	assert isinstance(pull, dict)
	pull["head"] = {"sha": "f" * 40}
	with pytest.raises(PublicationError, match="integration identity"):
		_publisher(api).prepare(7, event=event, validation_only=True)
	assert api.writes == []


def test_helper_mismatch_is_rejected_before_accessing_product() -> None:
	api = GitHub()
	with pytest.raises(PublicationError, match="helper"):
		Publisher(
			api,
			Context(
				repository="o/r",
				provider_repository="o/provider",
				provider_sha=PROVIDER,
				helper_sha=SOURCE,
				run_id=100,
				attempt=1,
				run_source_sha=SOURCE,
				run_head_sha=PR_HEAD,
			),
		)
	assert api.writes == []


def test_complete_release_uses_both_verified_packages_without_admin_api() -> None:
	api = GitHub()
	publisher, artifact_id = _ready(api)
	result = publisher.publish(7, artifact_id)
	assert result["status"] == "published"
	assert api.tags["v2.1.0"] == SOURCE
	assert api.releases[-1]["draft"] is False
	assert api.releases[-1]["immutable"] is False
	assert api.uploads == {
		"package-linux-2.1.0.zip": b"linux",
		"package-linux-container-2.1.0.zip": b"linux-container",
	}
	assert str(api.releases[-1]["body"]).startswith(NOTES)
	before = copy.deepcopy((api.releases, api.tags, api.writes))
	assert publisher.prepare(7, event=_event(api))["status"] == "already-complete"
	assert before == (api.releases, api.tags, api.writes)


def test_interrupted_upload_resumes_only_missing_assets_after_prose_edits() -> None:
	api = GitHub()
	publisher, artifact_id = _ready(api)
	api.fail_upload = "package-linux-container-2.1.0.zip"
	with pytest.raises(PublicationError, match="interrupted"):
		publisher.publish(7, artifact_id)
	assert api.releases[-1]["draft"] is True
	assert api.writes.count("package-linux-2.1.0.zip") == 1
	candidate = _candidate_from_artifact(api, artifact_id)
	original_receipt = api.releases[-1]["body"]
	api.pull["title"] = "edited after the partial write"
	api.pull["body"] = "## Release\n- No release: a later prose edit"
	assert publisher.recover(7)["candidate"] == candidate
	api.fail_upload = ""
	assert publisher.publish(7, artifact_id)["status"] == "published"
	assert api.writes.count("package-linux-2.1.0.zip") == 1
	assert api.writes.count("package-linux-container-2.1.0.zip") == 1
	assert api.releases[-1]["body"] == original_receipt
	assert api.tags["v2.1.0"] == SOURCE


def test_recovery_preserves_matching_draft_receipt_when_rebuilt_assets_change() -> None:
	api = GitHub()
	publisher, candidate_artifact_id = _ready(api)
	api.fail_publish = True
	with pytest.raises(PublicationError, match="interrupted publication"):
		publisher.publish(7, candidate_artifact_id)
	release = api.releases[-1]
	assert release["draft"] is True
	original_body = release["body"]
	original_uploads = copy.deepcopy(api.uploads)

	candidate = _candidate_from_artifact(api, candidate_artifact_id)
	api.fail_publish = False
	api.run_overrides["run_attempt"] = 2
	api.build(candidate, attempt=2)
	recovery = _publisher(api, attempt=2)

	assert recovery.publish(7, candidate_artifact_id)["status"] == "published"
	assert release["body"] == original_body
	assert api.uploads == original_uploads
	assert api.writes.count("package-linux-2.1.0.zip") == 1
	assert api.writes.count("package-linux-container-2.1.0.zip") == 1


def test_recovery_does_not_fill_missing_draft_asset_with_different_bytes() -> None:
	api = GitHub()
	publisher, candidate_artifact_id = _ready(api)
	api.fail_upload = "package-linux-container-2.1.0.zip"
	with pytest.raises(PublicationError, match="interrupted"):
		publisher.publish(7, candidate_artifact_id)
	release = api.releases[-1]
	original_body = release["body"]
	before_writes = copy.deepcopy(api.writes)

	candidate = _candidate_from_artifact(api, candidate_artifact_id)
	api.fail_upload = ""
	api.run_overrides["run_attempt"] = 2
	api.build(candidate, attempt=2)
	recovery = _publisher(api, attempt=2)
	with pytest.raises(
		PublicationError, match="current verified output does not match its recorded digest"
	):
		recovery.publish(7, candidate_artifact_id)

	assert release["draft"] is True
	assert release["body"] == original_body
	assert api.writes == before_writes
	assert "package-linux-container-2.1.0.zip" not in api.uploads


@pytest.mark.parametrize(
	"conflict", ["tag", "notes", "asset", "duplicate-draft", "evidence", "producer"]
)
def test_conflicts_fail_without_forbidden_release_writes(conflict: str) -> None:
	api = GitHub()
	publisher, artifact_id = _ready(api)
	if conflict == "tag":
		api.tags["v2.1.0"] = BASE
	elif conflict == "evidence":
		api.archives[301] = b"substituted artifact"
	elif conflict == "producer":
		api.jobs[-1]["conclusion"] = "failure"
	else:
		publisher.publish(7, artifact_id)
		if conflict == "notes":
			api.releases[-1]["body"] = "edited notes"
		elif conflict == "asset":
			api.releases[-1]["assets"] = []
		else:
			api.releases[-1]["draft"] = True
			api.releases.append(copy.deepcopy(api.releases[-1]))
	before = copy.deepcopy((api.writes, api.releases, api.tags))
	with pytest.raises(PublicationError):
		publisher.publish(7, artifact_id)
	assert before == (api.writes, api.releases, api.tags)
