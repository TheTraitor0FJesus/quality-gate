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
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

if __package__ in {None, ""}:
	sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
	__package__ = "quality_gate"

from .adaptive import Inputs, candidate_inputs
from .ci_inputs import independent_tests
from .contracts import Manifest, load_manifest
from .operation_support import run_probe
from .progress import report

_PROVIDER = "TheTraitor0FJesus/quality-gate"
_WORKFLOW = ".github/workflows/quality.yml"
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
	"""Only the offline, dependency-free policy installation is predictable before setup."""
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
		and not manifest.documentation
		and not manifest.supplemental_tests
		and all(
			not item.dependency_inputs and item.python_version == "3.12" for item in manifest.python
		)
	)


def public_api(path: str) -> dict[str, Any]:
	# The caller does not grant actions:read. Never forward a token or trust a local cache.
	data = subprocess.check_output(
		[
			"curl",
			"--silent",
			"--fail",
			"--max-time",
			"10",
			"--max-filesize",
			str(_MAX_RESPONSE),
			f"https://api.github.com/repos/{path}",
		],
		timeout=15,
	)
	value = json.loads(data)
	if path.endswith("/pulls") and isinstance(value, list):
		return {"pulls": value}
	if not isinstance(value, dict):
		raise ValueError("invalid Actions response")
	return value


def _successful(job: dict[str, Any]) -> bool:
	return bool(job["status"] == "completed" and job["conclusion"] == "success")


def _jobs(response: dict[str, Any], run: int, marker: str) -> int | None:
	jobs = response["jobs"]
	if response["total_count"] != len(_JOBS) or len(jobs) != len(_JOBS):
		return None
	by_name = {item["name"]: item for item in jobs}
	duration = 0
	for name in _JOBS:
		job = by_name.get(f"Quality Gate / {name}")
		if not job or not _successful(job) or job["run_id"] != run:
			return None
		if name in ("Quality checks", "Full pytest"):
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


def _source(root: Path, run: dict[str, Any], context: Context, base: str, sha: str) -> bool:
	head = run["head_sha"]
	if not re.fullmatch("[0-9a-f]{40}", head):
		return False
	if run["event"] in {"workflow_dispatch", "push"}:
		if run["head_branch"] != context.default_branch or head != base:
			return False
		return _managed(root, context, (base,))
	if run["event"] != "pull_request" or len(run["pull_requests"]) != 1:
		return False
	pull = run["pull_requests"][0]
	if (
		pull["base"]["sha"] != base
		or pull["base"]["ref"] != context.default_branch
		or pull["head"]["sha"] != head
		or head in {base, sha}
		or (run["path"] != _WORKFLOW and pull["head"]["ref"] != run["head_branch"])
	):
		return False
	if run_probe(
		["git", "merge-base", "--is-ancestor", head, sha], cwd=root, timeout=10
	).returncode:
		return False
	return _managed(root, context, (base, head))


def _managed(
	root: Path, context: Context, commits: tuple[str, ...], api: _API | None = None
) -> bool:
	# A PR-controlled caller could imitate job names alongside an unrelated workflow call.
	template = Path(__file__).resolve().parents[1] / "templates/quality.yml"
	expected = template.read_text(encoding="utf-8").replace(
		"<40-character-commit-sha>", context.pin
	)
	for commit in commits:
		source = run_probe(["git", "show", f"{commit}:{_WORKFLOW}"], cwd=root, timeout=10)
		data = source.stdout
		if source.returncode:
			# A squash can make the original PR head unreachable from the push checkout.
			if not api:
				return False
			blob = api(f"{context.repository}/contents/{_WORKFLOW}?ref={commit}")
			if blob["type"] != "file" or blob["encoding"] != "base64":
				return False
			data = base64.b64decode(blob["content"].replace("\n", ""), validate=True)
		if re.sub(r" # v[0-9]+\.[0-9]+\.[0-9]+(?=\n)", "", data.decode()) != expected:
			return False
	return True


def _authority(run: dict[str, Any], context: Context) -> bool:
	return bool(
		_successful(run)
		and (
			run["path"] == _WORKFLOW
			or (run["head_branch"] and run["path"] == f"{_WORKFLOW}@{run['head_branch']}")
		)
		and run["repository"]["full_name"] == context.repository
		and len(run["referenced_workflows"]) == 1
		and run["referenced_workflows"][0]["path"] == f"{_PROVIDER}/{_WORKFLOW}@{context.pin}"
		and run["referenced_workflows"][0]["sha"] == context.pin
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


def _baseline_key(context: Context, inputs: Inputs, anchor: str) -> str:
	return hashlib.sha256(
		json.dumps([context.pin, context.runtime, inputs.python, anchor]).encode()
	).hexdigest()


def _lookup(
	root: Path,
	context: Context,
	sha: str,
	base: str,
	api: _API,
	inputs: Inputs,
	fresh: Plan,
	ordinary: bool,
) -> Plan:
	head = context.head
	marker = f"Verified PR {fresh.proof} {sha}" if fresh.proof and context.edited else ""
	if context.event == "push":
		merged = _merged_pull(root, context, sha, base, api)
		if merged:
			number, head = merged
			digest = _proof(context, inputs.candidate, base, number, head)
			marker = f"Verified PR {digest} [0-9a-f]{{40}}"
	if not ordinary and not marker:
		return fresh
	prefix = f"{context.repository}/actions"
	runs = api(f"{prefix}/workflows/quality.yml/runs?status=success&per_page=20")
	for run in runs["workflow_runs"][:20]:
		if not _authority(run, context):
			continue
		exact = (
			marker
			and run["event"] == "pull_request"
			and run["head_sha"] == head
			and _managed(root, context, (base, head, sha), api)
		)
		if not exact and not (ordinary and _source(root, run, context, base, sha)):
			continue
		run_id = run["id"]
		duration = _jobs(
			api(f"{prefix}/runs/{run_id}/attempts/1/jobs"),
			run_id,
			marker if exact else f"Fresh Python {_baseline_key(context, inputs, base)}",
		)
		if duration is not None:
			reason = (
				"exact verified PR inputs" if exact else "compatible successful Actions baseline"
			)
			return Plan("reuse", reason, fresh.key, run_id, duration)
	return Plan("fresh", "no compatible successful Actions baseline", fresh.key, proof=fresh.proof)


def select(root: Path, context: Context, sha: str, base: str | None, api: _API) -> Plan:
	manifest = load_manifest(root)
	if not _supported(manifest, context):
		return Plan("fresh", "no predictable offline Python installation or adapter requires setup")
	inputs = candidate_inputs(root, manifest, commit=sha)
	if not inputs or not independent_tests(root, sha, manifest):
		return Plan("fresh", "uncertain Python analysis or behavioral inputs")
	key = _baseline_key(context, inputs, sha if context.event == "push" else base or sha)
	if not base or context.event == "workflow_dispatch":
		return Plan("fresh", "full route or no verified base", key)
	proof = ""
	if context.event == "pull_request":
		if context.target != context.default_branch or not context.number or not context.head:
			return Plan("fresh", "missing identity or non-default PR target")
		proof = _proof(context, inputs.candidate, base, context.number, context.head)
		if context.retargeted:
			return Plan("fresh", "retargeted pull request", key, proof=proof)
	fresh = Plan(
		"fresh",
		"changed or uncertain Python inputs, layout, mode or configuration",
		key,
		proof=proof,
	)
	try:
		previous = candidate_inputs(root, manifest, commit=base)
		ordinary = bool(previous and previous.python == inputs.python and previous != inputs)
		return _lookup(root, context, sha, base, api, inputs, fresh, ordinary)
	except (OSError, ValueError, TypeError, KeyError, IndexError, subprocess.SubprocessError):
		return Plan("fresh", "Actions evidence unavailable or invalid", key, proof=proof)


def main() -> None:
	env = os.environ
	sha = env["GITHUB_SHA"]
	if not re.fullmatch("[0-9a-f]{40}", sha):
		raise ValueError("invalid candidate SHA")
	context = event_context()
	plan = select(Path.cwd(), context, sha, env.get("PLAN_BASE") or None, public_api)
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
			("key", plan.key),
			("proof", plan.proof),
			("runtime", context.runtime),
			("run", plan.run),
		):
			output.write(f"{name}={value}\n")


if __name__ == "__main__":
	main()
