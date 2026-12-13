"""Plan before setup in an isolated checkout of the pinned workflow revision."""

from __future__ import annotations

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


@dataclass(frozen=True)
class Plan:
	selection: str
	reason: str
	key: str = ""
	run: int = 0
	duration_ms: int = 0


verified_plan: ContextVar[tuple[Inputs, Plan] | None] = ContextVar("verified_plan", default=None)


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
	if not isinstance(value, dict):
		raise ValueError("invalid Actions response")
	return value


def _successful(job: dict[str, Any]) -> bool:
	return bool(job["status"] == "completed" and job["conclusion"] == "success")


def _jobs(response: dict[str, Any], run: int, key: str) -> int | None:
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
			if not any(
				step["name"] == f"Fresh Python {key}" and step["conclusion"] == "success"
				for step in job["steps"]
			):
				return None
			elapsed = datetime.fromisoformat(job["completed_at"]) - datetime.fromisoformat(
				job["started_at"]
			)
			duration = max(duration, int(elapsed.total_seconds() * 1000))
	return duration


def _source(root: Path, run: dict[str, Any], context: Context, base: str, sha: str) -> bool:
	head = run["head_sha"]
	if not re.fullmatch("[0-9a-f]{40}", head):
		return False
	if run["event"] == "workflow_dispatch":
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


def _managed(root: Path, context: Context, commits: tuple[str, ...]) -> bool:
	# A PR-controlled caller could imitate job names alongside an unrelated workflow call.
	template = Path(__file__).resolve().parents[1] / "templates/quality.yml"
	expected = template.read_text(encoding="utf-8").replace(
		"<40-character-commit-sha>", context.pin
	)
	for commit in commits:
		source = run_probe(["git", "show", f"{commit}:{_WORKFLOW}"], cwd=root, timeout=10)
		if (
			source.returncode
			or re.sub(r" # v[0-9]+\.[0-9]+\.[0-9]+(?=\n)", "", source.stdout.decode()) != expected
		):
			return False
	return True


def _authority(root: Path, run: dict[str, Any], context: Context, base: str, sha: str) -> bool:
	return bool(
		_successful(run)
		and (
			run["path"] == _WORKFLOW
			or (run["head_branch"] and run["path"] == f"{_WORKFLOW}@{run['head_branch']}")
		)
		and _source(root, run, context, base, sha)
		and run["repository"]["full_name"] == context.repository
		and len(run["referenced_workflows"]) == 1
		and run["referenced_workflows"][0]["path"] == f"{_PROVIDER}/{_WORKFLOW}@{context.pin}"
		and run["referenced_workflows"][0]["sha"] == context.pin
		and type(run["id"]) is int
		and run["id"] > 0
		and run["run_attempt"] == 1
	)


def select(root: Path, context: Context, sha: str, base: str | None, api: _API) -> Plan:
	manifest = load_manifest(root)
	if not _supported(manifest, context):
		return Plan("fresh", "no predictable offline Python installation or adapter requires setup")
	inputs = candidate_inputs(root, manifest, commit=sha)
	if not inputs or not independent_tests(root, sha, manifest):
		return Plan("fresh", "uncertain Python analysis or behavioral inputs")
	key = hashlib.sha256(
		json.dumps([context.pin, context.runtime, inputs.python, base or sha]).encode()
	).hexdigest()
	if not base:
		return Plan("fresh", "full route or no verified base", key)
	previous = candidate_inputs(root, manifest, commit=base)
	if not previous or previous.python != inputs.python or previous == inputs:
		return Plan(
			"fresh", "changed or uncertain Python inputs, layout, mode or configuration", key
		)
	try:
		prefix = f"{context.repository}/actions"
		runs = api(f"{prefix}/workflows/quality.yml/runs?status=success&per_page=20")
		for run in runs["workflow_runs"][:20]:
			if _authority(root, run, context, base, sha):
				number = run["id"]
				duration = _jobs(api(f"{prefix}/runs/{number}/attempts/1/jobs"), number, key)
				if duration is not None:
					return Plan(
						"reuse", "compatible successful Actions baseline", key, number, duration
					)
	except (OSError, ValueError, TypeError, KeyError, IndexError, subprocess.SubprocessError):
		return Plan("fresh", "Actions evidence unavailable or invalid", key)
	return Plan("fresh", "no compatible successful Actions baseline", key)


def main() -> None:
	env = os.environ
	sha = env["GITHUB_SHA"]
	if not re.fullmatch("[0-9a-f]{40}", sha):
		raise ValueError("invalid candidate SHA")
	context = Context(
		env["GITHUB_REPOSITORY"], env["PROVIDER_SHA"], runtime_key(), env["DEFAULT_BRANCH"]
	)
	plan = select(Path.cwd(), context, sha, env.get("PLAN_BASE") or None, public_api)
	report(
		f"{sha} repository, secrets, documentation and applicable web: fresh; "
		f"Python: {plan.selection} ({plan.reason}); baseline={plan.run or 'none'}"
	)
	with Path(env["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as output:
		for name, value in (
			(
				"applicable",
				str(any(c.tests_applicable for c in load_manifest(Path.cwd()).python)).lower(),
			),
			("selection", plan.selection),
			("key", plan.key),
			("runtime", context.runtime),
			("run", plan.run),
		):
			output.write(f"{name}={value}\n")


if __name__ == "__main__":
	main()
