from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping

from .publication import PublicationError, parse_decision, prepare, prepare_version
from .publication_artifacts import json_record
from .publication_config import validate_config
from .publication_evidence import positive, record, records
from .publication_flow_context import _PublisherContext
from .publication_flow_support import (
	MAX_NOTES_BYTES,
	PAGE_SIZE,
	RECEIPT_MARKER,
	_authority,
	_projection,
	_toml,
	canonical,
	sha,
)

_MAX_COMMITS = 250
_MERGE_PARENTS = 2
_VERSION_SCHEMA = 2


class _Preparation(_PublisherContext):
	def _releases(self) -> list[dict[str, object]]:
		result: list[dict[str, object]] = []
		for page in range(1, 101):
			items = records(self.api.get(f"/releases?per_page=100&page={page}"), "releases")
			result.extend(items)
			if len(items) < PAGE_SIZE:
				return result
		raise PublicationError("release history exceeds 10,000 entries")

	def _baseline(self) -> str:
		versions = [
			str(item["tag_name"])[1:]
			for item in self._releases()
			if not item.get("draft")
			and not item.get("prerelease")
			and re.fullmatch(
				r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", str(item.get("tag_name"))
			)
		]
		if not versions:
			raise PublicationError(
				"published stable baseline is unavailable; explicit bootstrap is required"
			)
		version = max(versions, key=lambda item: tuple(int(part) for part in item.split(".")))
		if self._tag(f"v{version}") is None:
			raise PublicationError("published baseline tag is missing")
		return version

	def _tag(self, tag: str) -> str | None:
		value = self.api.get(f"/git/ref/tags/{tag}")
		if value is None:
			return None
		for _ in range(4):
			identity = record(record(value, "tag").get("object"), "tag object")
			commit = sha(identity.get("sha"))
			if identity.get("type") == "commit":
				return commit
			if identity.get("type") != "tag":
				break
			value = self.api.get(f"/git/tags/{commit}")
		raise PublicationError("tag does not resolve to a commit within four indirections")

	def _pull(self, number: int, *, merged: bool) -> dict[str, object]:
		positive(number, "PR number")
		repository = record(self.api.get("/"), "repository")
		pull = record(self.api.get(f"/pulls/{number}"), "pull request")
		base = record(pull.get("base"), "PR base")
		if (
			pull.get("number") != number
			or repository.get("full_name") != self.context.repository
			or base.get("ref") != repository.get("default_branch")
			or record(base.get("repo"), "base repository").get("full_name")
			!= self.context.repository
		):
			raise PublicationError("PR does not target this repository's default branch")
		if merged and (
			pull.get("merged") is not True
			or not pull.get("merged_at")
			or record(pull.get("merged_by"), "PR merger").get("login")
			!= record(repository.get("owner"), "owner").get("login")
		):
			raise PublicationError("publication requires an owner-merged PR")
		return pull

	def _predecessor(self, source: str, base: str, head: str, count: int) -> str:
		"""Prove the frozen event's pre-merge base on the exact integration graph."""
		if not 0 < count <= _MAX_COMMITS:
			raise PublicationError("merge predecessor is unresolved: invalid PR commit count")
		cursor = source
		for distance in range(count):
			commit = record(self.api.get(f"/git/commits/{cursor}"), "integration commit")
			if commit.get("sha") != cursor:
				raise PublicationError("integration commit identity conflicts")
			parents = records(commit.get("parents"), "integration parents")
			identities = [sha(parent.get("sha")) for parent in parents]
			if len(identities) == _MERGE_PARENTS and distance == 0:
				if identities != [base, head]:
					raise PublicationError("merge parents differ from the frozen base and PR head")
				return base
			if len(identities) != 1:
				raise PublicationError("merge predecessor is unresolved")
			cursor = identities[0]
			if cursor == base:
				if distance not in {0, count - 1}:
					raise PublicationError("ambiguous rebased PR predecessor")
				return base
			if cursor == source:
				raise PublicationError("integration commit graph contains a cycle")
		raise PublicationError("merge predecessor is unresolved; retain the original merge event")

	def _metadata(self, source: str) -> tuple[str, dict[str, object], list[str]]:
		version = _authority(self.api.source(source, ".release/version.toml"))
		config = _toml(self.api.source(source, ".release/publisher.toml"))
		validate_config(config)
		projections = [
			_projection(self.api.source(source, str(item.get("path"))), item)
			for item in records(config.get("projections", []), "projections")
		]
		return version, config, projections

	def _integration(
		self, number: int, event: Mapping[str, object], validation_only: bool
	) -> tuple[dict[str, object], str, str, int]:
		pull = self._pull(number, merged=not validation_only)
		original = record(event.get("pull_request"), "original PR event")
		if original.get("number") != number:
			raise PublicationError("original event identifies another PR")
		source = sha(pull.get("merge_commit_sha"))
		head = sha(record(pull.get("head"), "PR head").get("sha"))
		original_base = record(original.get("base"), "original PR base")
		if (
			record(original.get("head"), "original PR head").get("sha") != head
			or original_base.get("ref") != record(pull.get("base"), "PR base").get("ref")
			or record(original_base.get("repo"), "original base repository").get("full_name")
			!= self.context.repository
		):
			raise PublicationError("event differs from the exact PR integration identity")
		if not validation_only and (
			event.get("action") != "closed"
			or original.get("merged") is not True
			or original.get("merge_commit_sha") != source
			or source != self.context.run_source_sha
			or head != self.context.run_head_sha
			or original.get("merged_at") != pull.get("merged_at")
			or record(original.get("merged_by"), "original merger") != pull.get("merged_by")
		):
			raise PublicationError("event does not authorize the exact final merged source")
		count = positive(original.get("commits"), "PR commit count")
		base = self._predecessor(source, sha(original_base.get("sha")), head, count)
		if validation_only:
			if pull.get("merged") is True or source != self.context.run_source_sha:
				raise PublicationError(
					"validation requires this run's exact proposed integration commit"
				)
			if record(pull.get("base"), "PR base").get("sha") != base:
				raise PublicationError("proposed integration base moved; rerun validation")
		return pull, source, base, count

	def prepare(
		self,
		number: int,
		*,
		event: Mapping[str, object],
		validation_only: bool = False,
	) -> dict[str, object]:
		"""Resolve exact PR source and return validated, no-release, or a candidate envelope."""
		pull, source, base, count = self._integration(number, event, validation_only)
		version, config, projections = self._metadata(source)
		base_version = _authority(self.api.source(base, ".release/version.toml"))
		if version != base_version and not validation_only:
			completed = self._completed(pull, source, version, config, projections)
			if completed is not None:
				return completed
			if self._original_artifacts(number):
				return self.recover(number)
		baseline = self._baseline()
		result = prepare_version(
			version=version, base_version=base_version, baseline=baseline, projections=projections
		)
		if (
			not result["release"]
			and version != baseline
			and not self._pending_authorized(source, version)
		):
			raise PublicationError(
				"unauthorized/unresolved release state: unchanged unpublished version; "
				"recover the original authorized PR, never this unrelated merge"
			)
		notes = ""
		if result["release"]:
			notes = self.api.source(source, ".release/notes.md")
			if not notes.strip() or len(notes.encode("utf-8")) > MAX_NOTES_BYTES:
				raise PublicationError("source release notes must be nonempty and at most 64 KiB")
		if validation_only:
			return result
		if not result["release"]:
			return {**result, "status": "no-release"}
		candidate = {
			"schema": _VERSION_SCHEMA,
			"repository": self.context.repository,
			"pr": number,
			"source_sha": source,
			"base_sha": base,
			"merged_at": pull.get("merged_at"),
			"base_version": base_version,
			"integration_commits": count,
			"version": version,
			"notes": notes,
			"notes_sha256": hashlib.sha256(notes.encode("utf-8")).hexdigest(),
			"provider_repository": self.context.provider_repository,
			"provider_sha": self.context.provider_sha,
			"origin_run_id": self.context.run_id,
			"origin_attempt": self.context.attempt,
			"origin_run_head_sha": self.context.run_head_sha,
			"config": config,
		}
		return {
			"status": "build-required",
			"version": version,
			"source_sha": source,
			"candidate": candidate,
		}

	def _pending_authorized(self, source: str, version: str) -> bool:
		for artifact in self.artifacts.pages("/actions/artifacts", "artifacts"):
			match = re.fullmatch(
				r"release-candidate-pr-([0-9]+)-[0-9]+-[0-9]+", str(artifact.get("name"))
			)
			if match is None or artifact.get("expired") is not False:
				continue
			try:
				candidate = self._candidate(
					int(match[1]),
					positive(artifact.get("id"), "candidate artifact ID"),
					pending_version=version,
				)
				if self._ancestor(candidate, source):
					return True
			except PublicationError:
				# A broken envelope cannot authorize a merge or veto a separate proven one.
				continue
		return False

	def _ancestor(self, candidate: Mapping[str, object], source: str) -> bool:
		original = sha(candidate.get("source_sha"))
		comparison = record(
			self.api.get(f"/compare/{original}...{source}"), "pending release ancestry"
		)
		return (
			comparison.get("status") in {"ahead", "identical"}
			and record(comparison.get("merge_base_commit"), "pending merge base").get("sha")
			== original
		)

	def _existing(self, version: str) -> dict[str, object] | None:
		matches = [item for item in self._releases() if item.get("tag_name") == f"v{version}"]
		if len(matches) > 1:
			raise PublicationError("duplicate conflicting releases or drafts")
		return matches[0] if matches else None

	def _completed(
		self,
		pull: Mapping[str, object],
		source: str,
		version: str,
		config: Mapping[str, object],
		projections: list[str],
	) -> dict[str, object] | None:
		release = self._existing(version)
		if release is None or release.get("draft") is True:
			return None
		body = str(release.get("body", ""))
		if body.count(RECEIPT_MARKER) != 1 or not body.endswith("-->\n"):
			raise PublicationError("existing publication lacks the original candidate receipt")
		receipt = json_record(body.split(RECEIPT_MARKER)[1].removesuffix("-->\n").encode("utf-8"))
		candidate = record(receipt.get("candidate"), "completed candidate")
		if candidate.get("source_sha") != source or candidate.get("pr") != pull.get("number"):
			raise PublicationError(
				"existing publication belongs to a different authorized candidate"
			)
		self._validate_candidate(candidate, pull)
		if candidate.get("config") != config or any(item != version for item in projections):
			raise PublicationError("completed release source projections or contract conflict")
		self._readback(release, candidate, receipt)
		return {"status": "already-complete", "version": version, "source_sha": source}

	def _validate_candidate(
		self, candidate: Mapping[str, object], pull: Mapping[str, object]
	) -> None:
		if type(candidate.get("schema")) is int and candidate.get("schema") == 1:
			self._validate_legacy_candidate(candidate, pull)
			return
		if type(candidate.get("schema")) is not int or candidate.get("schema") != _VERSION_SCHEMA:
			raise PublicationError("unsupported retained candidate schema")
		source = sha(candidate.get("source_sha"))
		base = sha(candidate.get("base_sha"))
		head = sha(candidate.get("origin_run_head_sha"))
		self._predecessor(
			source, base, head, positive(candidate.get("integration_commits"), "PR commit count")
		)
		version, config, projections = self._metadata(source)
		notes = self.api.source(source, ".release/notes.md")
		base_version = _authority(self.api.source(base, ".release/version.toml"))
		if (
			candidate.get("repository") != self.context.repository
			or candidate.get("provider_repository") != self.context.provider_repository
			or candidate.get("pr") != pull.get("number")
			or source != pull.get("merge_commit_sha")
			or head != record(pull.get("head"), "PR head").get("sha")
			or candidate.get("merged_at") != pull.get("merged_at")
			or candidate.get("version") != version
			or candidate.get("base_version") != base_version
			or version == base_version
			or candidate.get("config") != config
			or candidate.get("notes") != notes
			or not notes.strip()
			or len(notes.encode("utf-8")) > MAX_NOTES_BYTES
			or candidate.get("notes_sha256") != hashlib.sha256(notes.encode("utf-8")).hexdigest()
			or any(item != version for item in projections)
		):
			raise PublicationError(
				"retained candidate conflicts with authorization or exact source"
			)
		sha(candidate.get("provider_sha"))

	def _validate_transition(self, candidate: Mapping[str, object]) -> None:
		version, _, projections = self._metadata(sha(candidate["source_sha"]))
		base_version = _authority(
			self.api.source(sha(candidate["base_sha"]), ".release/version.toml")
		)
		baseline = self._baseline()
		if candidate.get("schema") == 1:
			prepare(
				body=str(candidate["body"]),
				version=version,
				base_version=base_version,
				baseline=baseline,
				projections=projections,
			)
		else:
			prepare_version(
				version=version,
				base_version=base_version,
				baseline=baseline,
				projections=projections,
			)

	def _validate_legacy_candidate(
		self, candidate: Mapping[str, object], pull: Mapping[str, object]
	) -> None:
		source = sha(candidate.get("source_sha"))
		version, config, projections = self._metadata(source)
		notes = self.api.source(source, ".release/notes.md")
		if parse_decision(str(candidate.get("body") or "")).get("Version") != version:
			raise PublicationError("original candidate decision does not authorize its version")
		if (
			candidate.get("schema") != 1
			or candidate.get("repository") != self.context.repository
			or candidate.get("provider_repository") != self.context.provider_repository
			or candidate.get("pr") != pull.get("number")
			or source != pull.get("merge_commit_sha")
			or candidate.get("base_sha") != record(pull.get("base"), "PR base").get("sha")
			or candidate.get("origin_run_head_sha")
			!= record(pull.get("head"), "PR head").get("sha")
			or candidate.get("body") != pull.get("body")
			or candidate.get("merged_at") != pull.get("merged_at")
			or candidate.get("version") != version
			or candidate.get("config") != config
			or candidate.get("notes") != notes
			or candidate.get("notes_sha256") != hashlib.sha256(notes.encode("utf-8")).hexdigest()
			or any(item != version for item in projections)
		):
			raise PublicationError(
				"retained original candidate conflicts with PR decision or exact source; "
				"restore original body"
			)

	def _candidate(
		self, number: int, artifact_id: int, *, pending_version: str | None = None
	) -> dict[str, object]:
		artifact, files = self.artifacts.read(artifact_id)
		if set(files) != {"candidate.json"}:
			raise PublicationError("candidate envelope artifact must contain only candidate.json")
		candidate = json_record(files["candidate.json"])
		if pending_version is not None and candidate.get("version") != pending_version:
			raise PublicationError("unrelated candidate version")
		self._validate_candidate(candidate, self._pull(number, merged=True))
		run_id = positive(candidate.get("origin_run_id"), "original run ID")
		attempt = positive(candidate.get("origin_attempt"), "original attempt")
		job = self.artifacts.jobs_for_attempt(
			run_id, "Prepare release / Prepare candidate", attempt, ["Prepare candidate"]
		)
		config = record(candidate.get("config"), "candidate configuration")
		self.artifacts.prove(
			artifact,
			job=job,
			repository=self.context.repository,
			run_id=run_id,
			run_head_sha=sha(candidate.get("origin_run_head_sha")),
			current_attempt=attempt,
			provider_repository=str(candidate.get("provider_repository")),
			provider_sha=sha(candidate.get("provider_sha")),
			workflow=str(config.get("workflow")),
			name=f"release-candidate-pr-{number}-{run_id}-{attempt}",
			checks=["Prepare candidate"],
		)
		return candidate

	def _original_artifacts(self, number: int) -> list[dict[str, object]]:
		artifacts = self.artifacts.pages("/actions/artifacts", "artifacts")
		return [
			item
			for item in artifacts
			if re.fullmatch(rf"release-candidate-pr-{number}-[0-9]+-[0-9]+", str(item.get("name")))
			and item.get("expired") is False
		]

	def recover(self, number: int) -> dict[str, object]:
		"""Recover by PR identity using proven original envelopes, never an editable body alone."""
		self._recovery_context()
		pull = self._pull(number, merged=True)
		source = sha(pull.get("merge_commit_sha"))
		version, config, projections = self._metadata(source)
		completed = self._completed(pull, source, version, config, projections)
		if completed is not None:
			return completed
		matches = self._original_artifacts(number)
		if not matches:
			raise PublicationError(
				"original candidate envelope is missing or expired; "
				"rerun its original merge event or prepare a new reviewed PR"
			)
		candidates = [
			(
				positive(item.get("id"), "candidate artifact ID"),
				self._candidate(number, positive(item.get("id"), "candidate artifact ID")),
			)
			for item in matches
		]
		if len({canonical(candidate) for _, candidate in candidates}) != 1:
			raise PublicationError("original candidate envelope lookup is ambiguous")
		artifact_id, candidate = min(candidates, key=lambda item: item[0])
		self._validate_transition(candidate)
		return {
			"status": "build-required",
			"version": version,
			"source_sha": source,
			"candidate": candidate,
			"candidate_artifact_id": artifact_id,
		}

	def _recovery_context(self) -> None:
		run = self.artifacts.run(self.context.run_id, expected_attempt=self.context.attempt)
		if run.get("event") == "workflow_dispatch":
			repository = record(self.api.get("/"), "repository")
			if run.get("head_branch") != repository.get("default_branch"):
				raise PublicationError("recovery tooling must run from the default branch")
			if run.get("head_sha") != self.context.run_source_sha:
				raise PublicationError("recovery tooling source differs from its Actions run")
