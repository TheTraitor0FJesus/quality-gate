"""Revalidate Actions authority at the consumer before entering the staged Gate."""

from __future__ import annotations

import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

if __package__ in {None, ""}:
	sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
	__package__ = "quality_gate"

from .adaptive import candidate_inputs
from .ci_plan import Context, event_context, public_api, select, verified_plan
from .contracts import Verdict, load_manifest
from .runner import check


def check_candidate(
	root: Path,
	context: Context,
	sha: str,
	base: str,
	api: Callable[[str], dict[str, Any]],
	expected_run: int,
) -> Verdict:
	plan = select(root, context, sha, base, api)
	inputs = candidate_inputs(root, load_manifest(root), commit=sha)
	if not inputs or plan.selection != "reuse" or plan.run != expected_run:
		raise ValueError("Actions baseline changed; fresh verification required")
	token = verified_plan.set((inputs, plan))
	try:
		return check(root, base=base, head=sha)
	finally:
		verified_plan.reset(token)


if __name__ == "__main__":
	env = os.environ
	context = event_context()
	sys.exit(
		check_candidate(
			Path.cwd(),
			context,
			env["GITHUB_SHA"],
			env["QUALITY_GATE_BASE"],
			public_api,
			int(env["BASELINE_RUN"]),
		).exit_code
	)
