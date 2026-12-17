"""Plan before setup in an isolated checkout of the pinned workflow revision."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any

if __package__ in {None, ""}:
	sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
	__package__ = "quality_gate.ci"

from ..core.contracts import Manifest, load_manifest
from ..core.release_contract import ADAPTIVE_CALLER_PATH as _WORKFLOW
from ..process.adaptive import Inputs, candidate_inputs
from ..process.operation_support import run_probe
from ..process.progress import report
from .ci_inputs import compatible_scope, installed_key, markdown_only

_PROVIDER = "TheTraitor0FJesus/quality-gate"
_REUSABLE = ".github/workflows/quality.yml"
_JOBS = ("Verify candidate", "Quality checks", "Full pytest", "Quality Gate")
_API = Callable[[str], dict[str, Any]]
_MAX_RESPONSE = 2 * 1024 * 1024


@dataclass(frozen=True)
class Context:
	repository: str
	pin: str
	runtime: str
	default_branch: str
	event: str = ""
	number: int = 0
	head: str = ""
	target: str = ""
	edited: bool = False
	retargeted: bool = False
	resolved: str = ""


@dataclass(frozen=True)
class Plan:
	selection: str
	reason: str
	key: str = ""
	run: int = 0
	duration_ms: int = 0
	proof: str = ""


verified_plan: ContextVar[tuple[Inputs, Plan] | None] = ContextVar("verified_plan", default=None)


def event_context() -> Context:
	env = os.environ
	event = env["GITHUB_EVENT_NAME"]
	payload = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_bytes())
	pull = payload.get("pull_request", {})
	return Context(
		env["GITHUB_REPOSITORY"],
		env["PROVIDER_SHA"],
		runtime_key(),
		env["DEFAULT_BRANCH"],
		event,
		pull.get("number", 0),
		pull.get("head", {}).get("sha", ""),
		pull.get("base", {}).get("ref", ""),
		payload.get("action") == "edited",
		"base" in payload.get("changes", {}),
	)


def runtime_key() -> str:
	"""Identify the hosted image and selected interpreter separately from installed packages."""
	if not os.getenv("ImageVersion") or sys.platform != "linux" or os.getenv("PYTHON_OVERRIDE"):
		return ""
	digest = hashlib.sha256(Path(sys.executable).read_bytes())
	for value in (
		platform.machine(),
		sys.version,
		os.environ["ImageVersion"],
		os.getenv("ImageOS"),
	):
		digest.update(str(value).encode() + b"\0")
	return digest.hexdigest()


def _supported(manifest: Manifest, context: Context) -> bool:
	return bool(
		context.runtime
		and context.repository != _PROVIDER
		and manifest.python
		and not manifest.supplemental_tests
		and all(item.python_version == "3.12" for item in manifest.python)
	)


def public_api(path: str) -> dict[str, Any]:
	if not os.getenv("GH_TOKEN"):
		raise ValueError("Actions read token unavailable")
	data = subprocess.check_output(["gh", "api", f"repos/{path}"], timeout=15)
	if len(data) > _MAX_RESPONSE:
		raise ValueError("oversized Actions response")
	value = json.loads(data)
	if path.endswith("/pulls") and isinstance(value, list):
		return {"pulls": value}
	if not isinstance(value, dict):
		raise ValueError("invalid Actions response")
	return value


def _successful(job: dict[str, Any]) -> bool:
	return bool(job["status"] == "completed" and job["conclusion"] == "success")


def _jobs(response: dict[str, Any], run: int, marker: str, group: str, prefix: str) -> int | None:
	jobs = response["jobs"]
	if response["total_count"] != len(jobs):
		return None
	by_name = {item["name"]: item for item in jobs}
	if len(by_name) != len(jobs):
		return None
	duration = 0
	required = {"static": {"Quality checks"}, "pytest": {"Full pytest"}, "both": set(_JOBS[1:3])}
	for name in _JOBS:
		job = by_name.get(f"{prefix} / {name}" if prefix else name)
		if not job or not _successful(job) or job["run_id"] != run:
			return None
		if name not in required[group]:
			continue
		matches = [
			step["name"]
			for step in job["steps"]
			if re.fullmatch(marker, step["name"]) and step["conclusion"] == "success"
		]
		if len(matches) != 1:
			return None
		marker = re.escape(matches[0])
		elapsed = datetime.fromisoformat(job["completed_at"]) - datetime.fromisoformat(
			job["started_at"]
		)
		duration = max(duration, int(elapsed.total_seconds() * 1000))
	return duration


def _source(root: Path, run: dict[str, Any], context: Context, base: str, sha: str) -> str:
	head = run["head_sha"]
	if not re.fullmatch("[0-9a-f]{40}", head):
		return ""
	if run["event"] in {"workflow_dispatch", "push"}:
		if run["head_branch"] != context.default_branch or head != base:
			return ""
		return _managed(root, context, (base,))
	if run["event"] != "pull_request" or len(run["pull_requests"]) != 1:
		return ""
	pull = run["pull_requests"][0]
	if (
		pull["base"]["sha"] != base
		or pull["base"]["ref"] != context.default_branch
		or pull["head"]["sha"] != head
		or head in {base, sha}
		or (run["path"] != _WORKFLOW and pull["head"]["ref"] != run["head_branch"])
	):
		return ""
	if run_probe(
		["git", "merge-base", "--is-ancestor", head, sha], cwd=root, timeout=10
	).returncode:
		return ""
	return _managed(root, context, (base, head))


def _caller(data: bytes, pin: str) -> str:
	from ..checks.consumer_workflow import validate_adaptive_events
	from ..core.workflow_yaml import workflow_document

	source = data.decode()
	validate_adaptive_events(source, _WORKFLOW)
	document = workflow_document(source)
	jobs = document["jobs"]
	expected = f"{_PROVIDER}/{_REUSABLE}@{pin}"
	calls = [(key, job) for key, job in jobs.items() if "uses" in job]
	if len(calls) != 1:
		return ""
	key, job = calls[0]
	if job["uses"] != expected or set(job) - {"name", "uses", "permissions", "with"}:
		return ""
	if job.get("with", {}) not in ({}, {"runner-os": "ubuntu-latest"}):
		return ""
	prefix = job.get("name", key)
	if not re.fullmatch(r"[A-Za-z0-9 _-]+", prefix):
		return ""
	# Additional jobs cannot impersonate the reusable workflow's namespaced jobs.
	for name, extra in jobs.items():
		if name != key and (
			"strategy" in extra or not re.fullmatch(r"[A-Za-z0-9 _-]+", extra.get("name", name))
		):
			return ""
	return str(prefix)


def _managed(
	root: Path, context: Context, commits: tuple[str, ...], api: _API | None = None
) -> str:
	prefixes = set()
	for commit in commits:
		source = run_probe(["git", "show", f"{commit}:{_WORKFLOW}"], cwd=root, timeout=10)
		data = source.stdout
		if source.returncode:
			if not api:
				return ""
			blob = api(f"{context.repository}/contents/{_WORKFLOW}?ref={commit}")
			if blob["type"] != "file" or blob["encoding"] != "base64":
				return ""
			data = base64.b64decode(blob["content"].replace("\n", ""), validate=True)
		prefixes.add(_caller(data, context.pin))
	return prefixes.pop() if len(prefixes) == 1 else ""


def _workflow_authority(run: dict[str, Any], context: Context) -> bool:
	if context.repository == _PROVIDER:
		return bool(run["path"] == _REUSABLE and not run.get("referenced_workflows"))
	return bool(
		(
			run["path"] == _WORKFLOW
			or (run["head_branch"] and run["path"] == f"{_WORKFLOW}@{run['head_branch']}")
		)
		and len(run["referenced_workflows"]) == 1
		and run["referenced_workflows"][0]["path"] == f"{_PROVIDER}/{_REUSABLE}@{context.pin}"
		and run["referenced_workflows"][0]["sha"] == context.pin
	)


def _authority(run: dict[str, Any], context: Context) -> bool:
	return bool(
		_successful(run)
		and _workflow_authority(run, context)
		and run["repository"]["full_name"] == context.repository
		and type(run["id"]) is int
		and run["id"] > 0
		and run["run_attempt"] == 1
	)


def _proof(context: Context, tree: str, base: str, number: int, head: str) -> str:
	return hashlib.sha256(
		json.dumps(
			[
				context.repository,
				context.pin,
				context.runtime,
				context.resolved,
				context.default_branch,
				base,
				number,
				head,
				tree,
			]
		).encode()
	).hexdigest()


def _merged_pull(
	root: Path, context: Context, sha: str, base: str, api: _API
) -> tuple[int, str] | None:
	parents = run_probe(["git", "rev-list", "--parents", "-1", sha], cwd=root, timeout=10)
	if parents.returncode or parents.stdout.decode().split()[1:2] != [base]:
		return None
	pulls = api(f"{context.repository}/commits/{sha}/pulls")["pulls"]
	if len(pulls) != 1:
		return None
	number = pulls[0]["number"]
	if type(number) is not int or number <= 0:
		return None
	pull = api(f"{context.repository}/pulls/{number}")
	head = pull["head"]["sha"]
	if (
		pull["merged"] is True
		and pull["merge_commit_sha"] == sha
		and pull["number"] == number
		and pull["base"]["ref"] == context.default_branch
		and head == pulls[0]["head"]["sha"]
		and re.fullmatch("[0-9a-f]{40}", head)
	):
		return number, head
	return None


def _markdown_proof(context: Context, tree: str, base: str, number: int, head: str) -> str:
	# The provider runs its own workflow at different PR and push SHAs.
	pin = base if context.repository == _PROVIDER else context.pin
	return _proof(replace(context, pin=pin, runtime="", resolved=""), tree, base, number, head)


def _baseline_key(context: Context, inputs: Inputs, anchor: str) -> str:
	return hashlib.sha256(
		json.dumps([context.pin, context.runtime, inputs.python, anchor]).encode()
	).hexdigest()


def _exact_marker(
	root: Path, context: Context, sha: str, base: str, api: _API, inputs: Inputs, fresh: Plan
) -> tuple[str, str]:
	head = context.head
	marker = f"Verified PR {fresh.proof} {sha}" if fresh.proof and context.edited else ""
	if context.event == "push":
		merged = _merged_pull(root, context, sha, base, api)
		if merged:
			number, head = merged
			is_docs = markdown_only(root, base, sha)
			digest = (_markdown_proof if is_docs else _proof)(
				context, inputs.candidate, base, number, head
			)
			label = "Markdown" if is_docs else "Verified PR"
			marker = f"{label} {digest} [0-9a-f]{{40}}"
	return head, marker


def _provider_tree(root: Path, sha: str, head: str, api: _API) -> bool:
	"""Without a reusable pin, require the PR source itself to match the trusted push."""

	def tree(commit: str) -> str:
		result = run_probe(
			["git", "rev-parse", "--verify", f"{commit}^{{tree}}"], cwd=root, timeout=10
		)
		if result.returncode:
			return str(api(f"{_PROVIDER}/git/commits/{commit}")["tree"]["sha"])
		return result.stdout.decode().strip()

	return tree(sha) == tree(head)


def _runs(context: Context, api: _API, expected_run: int | None) -> list[dict[str, Any]]:
	prefix = f"{context.repository}/actions"
	if expected_run is not None:
		return [api(f"{prefix}/runs/{expected_run}")]
	workflow = Path(_REUSABLE if context.repository == _PROVIDER else _WORKFLOW).name
	return list(
		api(f"{prefix}/workflows/{workflow}/runs?status=success&per_page=20")["workflow_runs"][:20]
	)


def _lookup(
	root: Path,
	context: Context,
	sha: str,
	base: str,
	api: _API,
	inputs: Inputs,
	fresh: Plan,
	ordinary: bool,
	group: str,
	expected_run: int | None,
) -> Plan:
	head, marker = _exact_marker(root, context, sha, base, api, inputs, fresh)
	if not ordinary and not marker:
		return fresh
	prefix = f"{context.repository}/actions"
	provider = context.repository == _PROVIDER
	if provider and (
		not marker.startswith("Markdown ") or not _provider_tree(root, sha, head, api)
	):
		return fresh
	for run in _runs(context, api, expected_run):
		if not _authority(run, context) or (expected_run is not None and run["id"] != expected_run):
			continue
		exact = marker and run["event"] == "pull_request" and run["head_sha"] == head
		caller = (
			""
			if provider
			else (
				_managed(root, context, (base, head, sha), api)
				if exact
				else (_source(root, run, context, base, sha) if ordinary else "")
			)
		)
		if not (exact if provider else caller):
			continue
		run_id = run["id"]
		markdown = exact and marker.startswith("Markdown ")
		duration = _jobs(
			api(f"{prefix}/runs/{run_id}/attempts/1/jobs"),
			run_id,
			marker if exact else f"Fresh Python {_baseline_key(context, inputs, base)}",
			"both" if markdown else group,
			caller,
		)
		if duration is not None:
			if markdown:
				return Plan("markdown", "verified Markdown-only merge", run=run_id)
			reason = (
				"exact verified PR inputs" if exact else "compatible successful Actions baseline"
			)
			return Plan("reuse", reason, fresh.key, run_id, duration)
	return fresh


def _pr_plan(root: Path, context: Context, sha: str, base: str, inputs: Inputs) -> Plan | None:
	if not context.target or not context.number or not context.head:
		return Plan("fresh", "missing identity")
	if markdown_only(root, base, sha):
		proof = _markdown_proof(context, inputs.candidate, base, context.number, context.head)
		return Plan(
			"markdown",
			"Markdown-only PR; code checks not required",
			proof=proof if context.target == context.default_branch else "",
		)
	if context.target != context.default_branch:
		return Plan("fresh", "non-default PR target")
	return None


def _eligibility(
	root: Path, context: Context, sha: str, manifest: Manifest, group: str
) -> tuple[bool, bool]:
	dependencies = any(item.dependency_inputs for item in manifest.python)
	eligible = _supported(manifest, context) and (not dependencies or bool(context.resolved))
	independent = eligible and not dependencies and compatible_scope(root, sha, manifest)
	exact = eligible and (
		(group == "static" and compatible_scope(root, sha, manifest, targets_only=True))
		or independent
		or (
			group != "static"
			and context.event in {"push", "pull_request"}
			and compatible_scope(root, sha, manifest, exact=True)
		)
	)
	return independent, exact


def _initial(
	root: Path,
	context: Context,
	sha: str,
	base: str | None,
	manifest: Manifest,
	inputs: Inputs,
	group: str,
) -> tuple[Plan, bool]:
	proof = ""
	if base and context.event == "pull_request":
		pr = _pr_plan(root, context, sha, base, inputs)
		if pr:
			return pr, False
		proof = _proof(context, inputs.candidate, base, context.number, context.head)
	independent, exact = _eligibility(root, context, sha, manifest, group)
	if not exact:
		if not (base and context.event == "push" and markdown_only(root, base, sha)):
			return Plan("fresh", "unverified execution or external inputs"), False
		proof = ""
	key = (
		_baseline_key(context, inputs, sha if context.event == "push" else base or sha)
		if independent
		else ""
	)
	return Plan("fresh", "no compatible successful Actions baseline", key, proof=proof), True


def select(
	root: Path,
	context: Context,
	sha: str,
	base: str | None,
	api: _API,
	*,
	group: str = "both",
	expected_run: int | None = None,
) -> Plan:
	manifest = load_manifest(root)
	inputs = candidate_inputs(root, manifest, commit=sha)
	if not inputs:
		return Plan("fresh", "uncertain candidate inputs")
	if context.event == "workflow_dispatch":
		base = None
	fresh, eligible = _initial(root, context, sha, base, manifest, inputs, group)
	if not base or context.retargeted or not eligible:
		return fresh
	try:
		previous = candidate_inputs(root, manifest, commit=base)
		ordinary = bool(
			fresh.key and previous and previous.python == inputs.python and previous != inputs
		)
		return _lookup(root, context, sha, base, api, inputs, fresh, ordinary, group, expected_run)
	except (
		OSError,
		ValueError,
		TypeError,
		KeyError,
		IndexError,
		AttributeError,
		subprocess.SubprocessError,
	):
		return replace(fresh, reason="Actions evidence unavailable or invalid")


def decide(root: Path, context: Context, sha: str, base: str | None, api: _API, group: str) -> Plan:
	"""Both groups remain runnable until their own pinned evidence is confirmed."""
	manifest = load_manifest(root)
	if (
		context.event != "workflow_dispatch"
		and _supported(manifest, context)
		and any(item.dependency_inputs for item in manifest.python)
		and not (base and context.event == "pull_request" and markdown_only(root, base, sha))
	):
		context = replace(context, resolved=installed_key(root, context.runtime, group))
	plan = select(root, context, sha, base, api, group=group)
	if not plan.run:
		return plan
	return select(root, context, sha, base, api, group=group, expected_run=plan.run)


def main() -> None:
	env = os.environ
	sha = env["GITHUB_SHA"]
	if not re.fullmatch("[0-9a-f]{40}", sha):
		raise ValueError("invalid candidate SHA")
	context = event_context()
	base = env.get("PLAN_BASE") or None
	group = env.get("CHECK_GROUP", "both")
	if group == "prepare":
		plan = Plan("fresh", "prepare for independent group decisions")
		if base and context.event == "pull_request" and markdown_only(Path.cwd(), base, sha):
			plan = select(Path.cwd(), context, sha, base, public_api)
	else:
		plan = decide(Path.cwd(), context, sha, base, public_api, group)
	tree = subprocess.check_output(
		["git", "rev-parse", "HEAD^{tree}"], timeout=10, text=True
	).strip()
	manifest = load_manifest(Path.cwd())
	report(
		f"{sha} repository, secrets, documentation and applicable web: fresh; "
		f"Python: {plan.selection} ({plan.reason}); baseline={plan.run or 'none'}; "
		f"prior longest job={plan.duration_ms}ms; provider={context.pin}; "
		f"runtime={context.runtime}; "
		f"policy={manifest.policy_release}; tree={tree}"
	)
	with Path(env["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
		for name, value in (
			(
				"applicable",
				str(any(c.tests_applicable for c in manifest.python)).lower(),
			),
			("selection", plan.selection),
			(
				"setup",
				"policy"
				if plan.selection == "markdown" and not manifest.documentation
				else "fresh",
			),
			("duration", plan.duration_ms),
			("key", plan.key),
			("proof", plan.proof),
			("runtime", context.runtime),
			("run", plan.run),
		):
			output.write(f"{name}={value}\n")


if __name__ == "__main__":
	main()
