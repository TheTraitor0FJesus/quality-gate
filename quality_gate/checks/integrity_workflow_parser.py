"""Project strict workflow documents onto the fields used by integrity policy."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from ruamel.yaml.comments import CommentedMap

from ..core.workflow_yaml import permission_mapping, validate_reference_keys, workflow_document

_JOB_ID = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*")
_QUALITY_CALL = re.compile(
	r"(?:TheTraitor0FJesus/quality-gate/|\./)\.github/workflows/quality\.yml(?:@[^\s]+)?",
	re.IGNORECASE,
)
_JOB_ID_COLUMN = 2
_JOB_FIELD_COLUMN = 4
_Permissions = tuple[tuple[str | None, str], ...]


@dataclass(frozen=True, slots=True)
class _WorkflowJob:
	id: str
	name: str | None
	timeout: int | None
	uses: str | None
	condition: str | bool | None
	needs: frozenset[str] | None
	inputs: Mapping[str, object]
	has_steps: bool
	has_matrix: bool
	permissions: _Permissions
	permissions_declared: bool

	@property
	def is_reusable(self) -> bool:
		return self.uses is not None

	@property
	def calls_quality(self) -> bool:
		return self.uses is not None and _QUALITY_CALL.fullmatch(self.uses) is not None


@dataclass(frozen=True, slots=True)
class _Workflow:
	path: str
	source: str
	uses: tuple[str, ...]
	jobs: tuple[_WorkflowJob, ...]
	events: frozenset[str]
	filters: Mapping[str, Mapping[str, object]]
	permissions: _Permissions
	concurrency_group: str | None
	concurrency_cancel: bool | None


def _mapping(value: object, field: str) -> Mapping[str, object]:
	if not isinstance(value, Mapping):
		raise ValueError(f"workflow {field} must be a mapping")
	return value


def _string(parent: Mapping[str, object], key: str) -> str | None:
	if key not in parent:
		return None
	value = parent[key]
	if not isinstance(value, str) or not value.strip():
		raise ValueError(f"workflow {key} must be a non-empty string")
	return value


def _names(value: object, field: str) -> list[str]:
	if (
		not isinstance(value, list)
		or not value
		or any(not isinstance(item, str) or not item.strip() for item in value)
	):
		raise ValueError(f"workflow {field} must be a non-empty list of strings")
	return value


def _triggers(value: object) -> tuple[frozenset[str], dict[str, Mapping[str, object]]]:
	filters: dict[str, Mapping[str, object]] = {}
	if isinstance(value, Mapping):
		names = list(value)
		for event, settings in value.items():
			if event == "schedule":
				if not isinstance(settings, list) or not settings:
					raise ValueError("workflow schedule must be a list")
				for entry in settings:
					_mapping(entry, "schedule entry")
				continue
			options = {} if settings is None else _mapping(settings, event)
			for key in (
				"branches",
				"branches-ignore",
				"tags",
				"tags-ignore",
				"types",
				"paths",
				"paths-ignore",
			):
				if key in options and any("${{" in item for item in _names(options[key], key)):
					raise ValueError(f"workflow {key} must be static")
			filters[event] = options
	else:
		names = _names([value] if isinstance(value, str) else value, "on")
	if (
		not names
		or len(set(names)) != len(names)
		or any(not re.fullmatch(r"[a-z_][a-z0-9_]*", name) for name in names)
	):
		raise ValueError("workflow requires distinct static event names")
	return frozenset(names), filters


def _permissions(parent: Mapping[str, object]) -> _Permissions:
	if "permissions" not in parent:
		return ()
	value = parent["permissions"]
	if isinstance(value, str) and value in {"read", "none", "write", "read-all", "write-all"}:
		return ((None, value),)
	return tuple(permission_mapping(value).items())


def _dependencies(job: Mapping[str, object]) -> frozenset[str] | None:
	if "needs" not in job:
		return None
	value = job["needs"]
	names = [value] if isinstance(value, str) else _names(value, "needs")
	if len(set(names)) != len(names) or any(not _JOB_ID.fullmatch(name) for name in names):
		raise ValueError("workflow needs must contain distinct static job IDs")
	return frozenset(names)


def _reference(parent: Mapping[str, object]) -> str | None:
	validate_reference_keys(parent)
	value = _string(parent, "uses")
	if value is not None and ("${{" in value or any(char.isspace() for char in value)):
		raise ValueError("workflow uses requires a static reference")
	return value


def _job(job_id: str, job: Mapping[str, object]) -> _WorkflowJob:
	if not _JOB_ID.fullmatch(job_id):
		raise ValueError("workflow requires static job IDs")
	timeout = job.get("timeout-minutes")
	if "timeout-minutes" in job and (not isinstance(timeout, int) or isinstance(timeout, bool)):
		raise ValueError("workflow timeout-minutes must be an integer")
	condition = job.get("if")
	if "if" in job and not isinstance(condition, (str, bool)):
		raise ValueError("workflow job condition must be a string or boolean")
	strategy = job.get("strategy", {})
	if not isinstance(strategy, Mapping) and not (
		isinstance(strategy, str) and strategy.strip() and "${{" not in strategy
	):
		raise ValueError("workflow strategy is unsupported")
	inputs = _mapping(job.get("with", {}), "job inputs")
	if any(not isinstance(value, (str, int, float, bool)) for value in inputs.values()):
		raise ValueError("workflow job inputs must be scalar values")
	return _WorkflowJob(
		id=job_id,
		name=_string(job, "name"),
		timeout=timeout if isinstance(timeout, int) else None,
		uses=_reference(job),
		condition=condition if isinstance(condition, (str, bool)) else None,
		needs=_dependencies(job),
		inputs=inputs,
		has_steps="steps" in job,
		has_matrix=isinstance(strategy, Mapping) and "matrix" in strategy,
		permissions=_permissions(job),
		permissions_declared="permissions" in job,
	)


def _step_references(job: Mapping[str, object]) -> list[str]:
	steps = job.get("steps", [])
	if not isinstance(steps, list):
		raise ValueError("workflow steps must be a sequence")
	return [
		reference for step in steps if (reference := _reference(_mapping(step, "step"))) is not None
	]


def _flow(value: object) -> bool:
	return isinstance(value, CommentedMap) and bool(value.fa.flow_style())


def _caller_permissions(parent: Mapping[str, object], column: int) -> None:
	if "permissions" not in parent:
		return
	value = parent["permissions"]
	permission_mapping(value)
	if value and isinstance(value, CommentedMap) and not _flow(value) and value.lc.col != column:
		raise ValueError("workflow permissions layout is unsupported by integrity")


def _caller_layout(document: Mapping[str, object], jobs: Mapping[str, object]) -> None:
	on = document["on"]
	if (
		_flow(on)
		or _flow(document.get("concurrency"))
		or (isinstance(on, Mapping) and _flow(on.get("push")))
	):
		raise ValueError("workflow trigger or concurrency layout is unsupported by integrity")
	if isinstance(jobs, CommentedMap) and jobs.lc.col != _JOB_ID_COLUMN:
		raise ValueError("workflow caller layout is unsupported by integrity")
	_caller_permissions(document, 2)
	for value in jobs.values():
		job = _mapping(value, "job")
		if (
			not job
			or _flow(job)
			or (isinstance(job, CommentedMap) and job.lc.col != _JOB_FIELD_COLUMN)
		):
			raise ValueError("workflow caller layout is unsupported by integrity")
		_caller_permissions(job, 6)


def _parse_workflow(path: Path, relative: str) -> _Workflow:
	try:
		text = path.read_text(encoding="utf-8-sig")
	except (OSError, UnicodeError) as error:
		raise ValueError("workflow is unreadable") from error
	return parse_workflow_source(text, relative)


def parse_workflow_source(text: str, relative: str) -> _Workflow:
	"""Apply the same bounded integrity contract to disk and generated workflows."""
	document = workflow_document(text)
	events, filters = _triggers(document.get("on"))
	raw_jobs = _mapping(document.get("jobs"), "jobs")
	if not raw_jobs:
		raise ValueError("workflow jobs must not be empty")
	jobs: list[_WorkflowJob] = []
	references: list[str] = []
	for job_id, value in raw_jobs.items():
		fields = _mapping(value, "job")
		job = _job(job_id, fields)
		jobs.append(job)
		if job.uses is not None:
			references.append(job.uses)
		references.extend(_step_references(fields))
	if any(job.calls_quality for job in jobs):
		_caller_layout(document, raw_jobs)
	concurrency = _mapping(document.get("concurrency", {}), "concurrency")
	cancel = concurrency.get("cancel-in-progress")
	if "cancel-in-progress" in concurrency and not isinstance(cancel, bool):
		raise ValueError("workflow cancel-in-progress must be a boolean")
	return _Workflow(
		relative,
		text,
		tuple(references),
		tuple(jobs),
		events,
		filters,
		_permissions(document),
		_string(concurrency, "group"),
		cancel if isinstance(cancel, bool) else None,
	)
