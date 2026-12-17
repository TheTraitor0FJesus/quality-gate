"""Authenticate successful local Python checks against inspected installation bytes."""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .. import __version__
from ..core.contracts import CheckResult, StageTiming, Status, Verdict
from ..environments.launcher import PreparedEnvironment
from ..environments.verification_evidence import (
	EngineIdentity,
	EvidenceProducer,
	EvidenceStore,
	engine_identity,
	repository_digest,
)
from ..process.adaptive import Inputs
from ..process.operation import GateOperation


def python_checks(prepared: PreparedEnvironment) -> dict[str, Status]:
	checks = {}
	for index, component in enumerate(prepared.manifest.python, 1):
		prefix = f"python.component_{index}"
		checks[f"{prefix}.deptry"] = (
			Status.PASSED if component.dependency_inputs else Status.NOT_APPLICABLE
		)
		for family in ("ruff", "format", "mypy"):
			checks[f"{prefix}.{family}"] = (
				Status.NOT_APPLICABLE
				if family == "mypy" and not component.typecheck
				else Status.PASSED
			)
	return checks


def reuse_results(
	operation: GateOperation, prepared: PreparedEnvironment, duration: int, producer: str
) -> list[CheckResult]:
	results = []
	for name, status in python_checks(prepared).items():
		if status == Status.NOT_APPLICABLE:
			results.append(
				CheckResult(
					name,
					status,
					"typing disabled" if name.endswith(".mypy") else "no dependency inputs",
					recovery_action="update the component contract if applicable",
				)
			)
			continue
		reason = "verified baseline; unchanged Python inputs and runtime"
		operation.check_timings[name] = StageTiming(
			name,
			0,
			"staged Python inputs",
			"reused",
			reason,
			original_elapsed_ms=duration,
			original_operation_id=producer,
		)
		results.append(CheckResult(name, status, reason))
	return results


@dataclass(frozen=True)
class Baseline:
	identity: dict[str, Any]
	engine: EngineIdentity
	inputs: Inputs
	prepared: PreparedEnvironment
	store: EvidenceStore
	start: str

	def lookup(self, operation: GateOperation) -> list[CheckResult]:
		hit = self.store.lookup(self.identity, expected_engine=self.engine)
		if (
			not hit
			or hit.outcome.get("status") != "passed"
			or hit.outcome.get("candidate") == self.inputs.candidate
			or not all(runtime.intact() for runtime in self.prepared.runtimes)
		):
			return []
		return reuse_results(
			operation,
			self.prepared,
			hit.producer.duration_ms,
			f"{hit.producer.operation}:{hit.producer.started_at}",
		)

	def publish(self, verdict: Verdict) -> None:
		if verdict.exit_code or not verdict.operation:
			return
		results = {item.check_id: item.status for item in verdict.results}
		if any(results.get(key) != status for key, status in python_checks(self.prepared).items()):
			return
		if engine_identity(Path(__file__).parents[1], version=__version__) != self.engine:
			return
		self.store.publish(
			self.identity,
			producer=EvidenceProducer(
				"quality-gate.check",
				self.engine,
				self.start,
				datetime.now(UTC).isoformat().replace("+00:00", "Z"),
				verdict.operation.elapsed_ms,
			),
			scope=self.identity["scope"],
			outcome={"status": "passed", "candidate": self.inputs.candidate},
		)


def staged_baseline(
	operation: GateOperation, inputs: Inputs, prepared: PreparedEnvironment
) -> Baseline | None:
	if not isinstance(prepared, PreparedEnvironment) or not prepared.runtimes:
		return None
	if any(not item.current or not item.contents for item in prepared.runtimes):
		return None
	engine = engine_identity(Path(__file__).parents[1], version=__version__)
	repository = repository_digest(operation.root)
	if not engine or not repository:
		return None
	identity = {
		"kind": "python.staged.v1",
		"repository": repository,
		"engine": engine.as_dict(),
		"scope": {"inputs": inputs.python},
		"policy": prepared.release_manifest.as_dict(),
		"installations": [item.contents for item in prepared.runtimes],
	}
	started = datetime.fromtimestamp(time.time() - (time.monotonic() - operation.started), UTC)
	return Baseline(
		identity,
		engine,
		inputs,
		prepared,
		EvidenceStore(operation.deadline),
		started.isoformat().replace("+00:00", "Z"),
	)
