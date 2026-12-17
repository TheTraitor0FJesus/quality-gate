"""Revalidate Actions authority at the consumer before entering the staged Gate."""

from __future__ import annotations

import os
import sys
from pathlib import Path

if __package__ in {None, ""}:
	sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
	__package__ = "quality_gate"

from .ci.ci_plan import Plan, verified_plan
from .core.contracts import Verdict, load_manifest
from .execution.runner import bootstrap_check, check
from .process.adaptive import candidate_inputs


def execute(root: Path, sha: str, base: str, plan: Plan, policy: str | None = None) -> Verdict:
	inputs = candidate_inputs(root, load_manifest(root), commit=sha)
	if plan.selection == "fresh":
		return check(root, base=base, head=sha)
	if not inputs or plan.selection not in {"markdown", "reuse"}:
		raise ValueError("Missing verified CI plan")
	token = verified_plan.set((inputs, plan))
	try:
		if policy:
			return bootstrap_check(root, base=base, head=sha, policy_release=policy)
		return check(root, base=base, head=sha)
	finally:
		verified_plan.reset(token)


if __name__ == "__main__":
	env = os.environ
	plan = Plan(
		env["SELECTION"],
		"confirmed group decision",
		run=int(env["BASELINE_RUN"]),
		duration_ms=int(env["BASELINE_DURATION"]),
	)
	policy = (
		env["QUALITY_GATE_POLICY_RELEASE"]
		if env["QUALITY_GATE_POLICY_BOOTSTRAP"] == "true"
		else None
	)
	sys.exit(
		execute(Path.cwd(), env["GITHUB_SHA"], env["QUALITY_GATE_BASE"], plan, policy).exit_code
	)
