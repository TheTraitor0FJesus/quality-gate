"""Structurally migrate consumer workflow references and effective permissions."""

from __future__ import annotations

import copy
import re
from collections.abc import MutableMapping
from typing import Any

from ruamel.yaml.comments import CommentedMap, CommentedSeq

from .release_contract import QUALITY_ONLY_ENGINE_MAJOR
from .workflow_yaml import dump_workflow, permission_mapping, workflow_document


def update_document(source: str, provider: str, sha: str, version: str) -> str:
	result = _update_document(source, provider, sha, version)
	if _update_document(result, provider, sha, version) != result:
		raise ValueError("workflow migration is not idempotent")
	return result


def _update_document(source: str, provider: str, sha: str, version: str) -> str:
	document = workflow_document(source)
	before = copy.deepcopy(document)
	allowed: set[tuple[str, ...]] = set()
	v5 = int(version.split(".")[0]) >= QUALITY_ONLY_ENGINE_MAJOR
	callers = _pin_jobs(document, provider, sha, version, allowed, v5)
	if callers and v5:
		_grant(document, (), allowed)
		_retarget(document)
		allowed.add(("on", "pull_request", "types"))
		for job in callers:
			grants = permission_mapping(job.get("permissions", document["permissions"]))
			if any(grants.get(scope) != "read" for scope in ("contents", "pull-requests")):
				raise ValueError(
					"Quality Gate caller effective permissions require both read grants"
				)
	if not _allowed_changes(before, document, (), allowed):
		raise ValueError("workflow migration changed an unrelated field")
	return dump_workflow(document, source)


def _pin_jobs(
	document: MutableMapping[str, Any],
	provider: str,
	sha: str,
	version: str,
	allowed: set[tuple[str, ...]],
	v5: bool,
) -> list[MutableMapping[str, Any]]:
	jobs = document.get("jobs")
	if not isinstance(jobs, MutableMapping):
		raise ValueError("workflow jobs have an unsupported format; expected a mapping")
	callers: list[MutableMapping[str, Any]] = []
	pattern = re.compile(
		re.escape(provider) + r"/\.github/workflows/([A-Za-z0-9_.-]+\.ya?ml)@"
		r"([A-Za-z0-9_./-]+|<40-character-commit-sha>)",
		re.IGNORECASE,
	)
	for job_id, job in jobs.items():
		if not isinstance(job, MutableMapping):
			raise ValueError("workflow job must be a mapping")
		uses = job.get("uses")
		if not isinstance(uses, str):
			continue
		match = pattern.fullmatch(uses)
		if match is None:
			if uses.casefold().startswith(provider.casefold() + "/.github/workflows/"):
				raise ValueError("a Quality Gate workflow reference has an unsupported format")
			continue
		job["uses"] = uses.rsplit("@", 1)[0] + "@" + sha
		allowed.add(("jobs", job_id, "uses"))
		_update_comment(job, version)
		if match[1].casefold() == "quality.yml":
			callers.append(job)
			if v5 and "permissions" in job:
				_grant(job, ("jobs", job_id), allowed)
	return callers


def _retarget(document: MutableMapping[str, Any]) -> None:
	on = document.get("on")
	if not isinstance(on, MutableMapping) or "pull_request" not in on:
		raise ValueError("v5 Quality Gate caller requires a block-style pull_request trigger")
	trigger = on["pull_request"]
	if trigger is None:
		trigger = CommentedMap()
		on["pull_request"] = trigger
	if not isinstance(trigger, MutableMapping):
		raise ValueError("pull_request trigger must be a mapping")
	types = trigger.get("types")
	if types is None:
		activities = CommentedSeq(["opened", "synchronize", "reopened", "edited"])
		activities.fa.set_flow_style()
		trigger["types"] = activities
	elif not isinstance(types, list) or any(not isinstance(item, str) for item in types):
		raise ValueError("pull_request types must be an activity list")
	elif "edited" not in types:
		types.append("edited")


def _grant(
	parent: MutableMapping[str, Any], path: tuple[str, ...], allowed: set[tuple[str, ...]]
) -> None:
	if "permissions" not in parent:
		parent["permissions"] = CommentedMap()
	grants = permission_mapping(parent["permissions"])
	for scope in ("contents", "pull-requests"):
		if scope in grants and grants[scope] != "read":
			raise ValueError(f"Quality Gate caller requires {scope}: read permissions")
		parent["permissions"][scope] = "read"
		allowed.add((*path, "permissions", scope))


def _update_comment(job: MutableMapping[str, Any], version: str) -> None:
	if not isinstance(job, CommentedMap):
		return
	comments = job.ca.items.get("uses")
	comment = comments[2].value.strip() if comments and comments[2] else ""
	if not comment or re.fullmatch(
		r"#\s*(?:(?:quality-gate\s+)?v[0-9]+\.[0-9]+\.[0-9]+|<release-tag>)", comment
	):
		job.yaml_add_eol_comment(f"v{version}", "uses", column=0)


def _allowed_changes(
	before: object, after: object, path: tuple[str, ...], allowed: set[tuple[str, ...]]
) -> bool:
	if path in allowed:
		return True
	if isinstance(after, MutableMapping) and (isinstance(before, MutableMapping) or before is None):
		old = before if isinstance(before, MutableMapping) else {}
		return all(
			_allowed_changes(old.get(key), after.get(key), (*path, key), allowed)
			for key in old.keys() | after.keys()
		)
	return bool(before == after)
