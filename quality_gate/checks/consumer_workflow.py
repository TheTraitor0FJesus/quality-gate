"""Structurally migrate consumer workflow references and effective permissions."""

from __future__ import annotations

import copy
import re
from collections.abc import MutableMapping
from typing import Any

from ruamel.yaml.comments import CommentedMap, CommentedSeq

from ..core.release_contract import ADAPTIVE_CALLER_PATH, QUALITY_ONLY_ENGINE_MAJOR
from ..core.workflow_yaml import (
	dump_workflow,
	permission_mapping,
	validate_reference_keys,
	workflow_document,
)
from .integrity_workflow_parser import parse_workflow_source

_EVENT_GROUP = (
	"-${{ (github.event_name != 'pull_request' || (github.event.action == 'edited' && "
	"!github.event.changes.base)) && github.run_id || 'candidate' }}"
)


def update_document(source: str, provider: str, sha: str, version: str) -> str:
	return migrate_document(source, provider, sha, version)[1]


def migrate_document(
	source: str, provider: str, sha: str, version: str, *, path: str | None = None
) -> tuple[int, str]:
	"""Discover and migrate all caller references from the same parsed document."""
	count, result = _update_document(source, provider, sha, version, path)
	if _update_document(result, provider, sha, version, path) != (count, result):
		raise ValueError("workflow migration is not idempotent")
	return count, result


def _update_document(
	source: str, provider: str, sha: str, version: str, path: str | None
) -> tuple[int, str]:
	document = workflow_document(source)
	references = _references(document, provider)
	if not references:
		return 0, source
	before = copy.deepcopy(document)
	allowed: set[tuple[str, ...]] = set()
	v5 = int(version.split(".")[0]) >= QUALITY_ONLY_ENGINE_MAJOR
	callers = _pin_jobs(references, sha, version, allowed, v5)
	if callers and v5:
		_grant(document, (), allowed)
		if adaptive_policy(version):
			_adaptive_events(document, callers, path)
			allowed.update({("concurrency", "group"), ("concurrency", "cancel-in-progress")})
		else:
			_retarget(document, manual=False)
		allowed.add(("on", "pull_request", "types"))
		allowed.add(("on", "workflow_dispatch"))
		for job in callers:
			grants = permission_mapping(job.get("permissions", document["permissions"]))
			if any(grants.get(scope) != "read" for scope in ("contents", "pull-requests")):
				raise ValueError(
					"Quality Gate caller effective permissions require both read grants"
				)
	if not _allowed_changes(before, document, (), allowed):
		raise ValueError("workflow migration changed an unrelated field")
	result = dump_workflow(document, source)
	if callers and v5:
		parse_workflow_source(result, ".github/workflows/quality.yml")
	return len(references), result


def adaptive_policy(version: str) -> bool:
	return tuple(map(int, version.removeprefix("v").split("."))) > (5, 2, 0)


def validate_adaptive_events(source: str, path: str) -> None:
	document = workflow_document(source)
	callers = [
		job
		for _, job, name in _references(document, "TheTraitor0FJesus/quality-gate")
		if name.casefold() == "quality.yml"
	]
	if callers:
		for job in callers:
			grants = permission_mapping(job.get("permissions", document.get("permissions")))
			if grants.get("actions") != "read":
				raise ValueError("Quality Gate caller requires actions: read")
		before = copy.deepcopy(document)
		_adaptive_events(document, callers, path)
		if before != document:
			raise ValueError("adaptive Quality Gate caller needs event migration")


def _adaptive_events(
	document: MutableMapping[str, Any], callers: list[MutableMapping[str, Any]], path: str | None
) -> None:
	events = _pr_events(document)
	if events is None:
		return
	if path is not None and path != ADAPTIVE_CALLER_PATH:
		raise ValueError(f"adaptive Quality Gate PR caller must use {ADAPTIVE_CALLER_PATH}")
	push = events.get("push")
	if isinstance(push, MutableMapping) and {"paths", "paths-ignore"}.intersection(push):
		raise ValueError("push path filters can leave gaps in Quality Gate history")
	_retarget(document, manual=True)
	if any("concurrency" in job for job in callers):
		raise ValueError("unsupported Quality Gate job concurrency")
	route = document.setdefault(
		"concurrency",
		CommentedMap(
			{
				"group": "quality-${{ github.workflow }}-${{ github.ref }}",
				"cancel-in-progress": True,
			}
		),
	)
	if not isinstance(route, MutableMapping) or route.get("cancel-in-progress") is not True:
		raise ValueError("unsupported Quality Gate concurrency")
	group = route.get("group")
	if not isinstance(group, str):
		raise ValueError("missing Quality Gate concurrency group")
	group = group.removesuffix(_EVENT_GROUP)
	if not re.fullmatch(
		r"[a-zA-Z0-9_-]+(?:\$\{\{ github.workflow \}\}-)?\$\{\{ github.ref \}\}", group
	):
		raise ValueError("unsupported Quality Gate concurrency group")
	route["group"] = group + _EVENT_GROUP


def _validate_quality_inputs(job: MutableMapping[str, Any]) -> None:
	inputs = job.get("with", {})
	if not isinstance(inputs, MutableMapping):
		raise ValueError("Quality Gate caller inputs must be a mapping")
	label = inputs.get("runner-os", "ubuntu-latest")
	if not isinstance(label, str) or re.match(r"(?i)^(windows|macos)(?:-|$)", label.strip()):
		raise ValueError("Quality Gate requires a Linux x86-64 runner")
	if {"parity", "parity-result-name"}.intersection(inputs):
		raise ValueError("remove obsolete parity inputs from the Quality Gate caller")


def _references(
	document: MutableMapping[str, Any], provider: str
) -> list[tuple[str, MutableMapping[str, Any], str]]:
	jobs = document.get("jobs")
	if not isinstance(jobs, MutableMapping):
		raise ValueError("workflow jobs have an unsupported format; expected a mapping")
	references: list[tuple[str, MutableMapping[str, Any], str]] = []
	pattern = re.compile(
		re.escape(provider) + r"/\.github/workflows/([A-Za-z0-9_.-]+\.ya?ml)@"
		r"([A-Za-z0-9_./-]+|<40-character-commit-sha>)",
		re.IGNORECASE,
	)
	for job_id, job in jobs.items():
		if not isinstance(job, MutableMapping):
			raise ValueError("workflow job must be a mapping")
		validate_reference_keys(job)
		uses = job.get("uses")
		if not isinstance(uses, str):
			if "uses" in job:
				raise ValueError("workflow job uses must be a string")
			continue
		match = pattern.fullmatch(uses)
		if match is None:
			if uses.casefold().startswith(provider.casefold() + "/.github/workflows/"):
				raise ValueError("a Quality Gate workflow reference has an unsupported format")
			continue
		if match[1].casefold() == "quality.yml":
			_validate_quality_inputs(job)
		references.append((job_id, job, match[1]))
	return references


def _pin_jobs(
	references: list[tuple[str, MutableMapping[str, Any], str]],
	sha: str,
	version: str,
	allowed: set[tuple[str, ...]],
	v5: bool,
) -> list[MutableMapping[str, Any]]:
	callers: list[MutableMapping[str, Any]] = []
	for job_id, job, workflow in references:
		job["uses"] = job["uses"].rsplit("@", 1)[0] + "@" + sha
		allowed.add(("jobs", job_id, "uses"))
		_update_comment(job, version)
		if workflow.casefold() == "quality.yml":
			callers.append(job)
			if v5 and (adaptive_policy(version) or "permissions" in job):
				_grant(job, ("jobs", job_id), allowed)
				if adaptive_policy(version):
					permissions = job["permissions"]
					if permissions.get("actions", "read") != "read":
						raise ValueError("Quality Gate caller requires actions: read")
					permissions["actions"] = "read"
					allowed.add(("jobs", job_id, "permissions", "actions"))
	return callers


def _pr_events(document: MutableMapping[str, Any]) -> MutableMapping[str, Any] | None:
	on = document.get("on")
	if isinstance(on, str):
		events = [on]
	elif isinstance(on, list) and all(isinstance(event, str) for event in on):
		events = on
	elif isinstance(on, MutableMapping):
		events = list(on)
	else:
		raise ValueError("Quality Gate caller requires valid workflow triggers")
	if "pull_request" not in events:
		return None
	if not isinstance(on, MutableMapping):
		raise ValueError("v5 Quality Gate caller requires a block-style pull_request trigger")
	return on


def _retarget(document: MutableMapping[str, Any], *, manual: bool) -> None:
	on = _pr_events(document)
	if on is None:
		return
	if manual:
		on.setdefault("workflow_dispatch", None)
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
	else:
		required = ("opened", "synchronize", "reopened", "edited") if manual else ("edited",)
		types.extend(activity for activity in required if activity not in types)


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
