from __future__ import annotations

import time
from contextlib import ExitStack, nullcontext
from dataclasses import replace
from pathlib import Path
from typing import Literal

from ..checks import integrity, secrets
from ..ci.ci_plan import Plan, verified_plan
from ..core.contracts import CheckResult, Manifest, Status, ValidationError, Verdict, load_manifest
from ..core.reporting import render
from ..environments import admission as queue_admission
from ..environments import launcher
from ..environments.admission import AdmissionError
from ..environments.distribution import DistributionError
from ..environments.launcher import PreparedEnvironment, prepare_bootstrap, prepare_policy
from ..environments.runtime import RuntimeUnavailable
from ..process import operation as operations
from ..process import snapshot as snapshots
from ..process import temp_workspace
from ..process.adaptive import Inputs, candidate_inputs
from ..process.operation import GateOperation, current_operation
from ..process.snapshot import CandidateSnapshot, SnapshotError
from ..process.temp_workspace import TemporaryWorkspaceError
from . import runner_domain, runner_process, runner_web
from .runner_domain import (
	EXIT_UNCHECKED,
	PythonComponent,
	QualityGateError,
	_manifest_error,
	_OperationResults,
	_planned_check_scopes,
	_progress,
	emit,
	load_components,
)
from .runner_environment_examples import (
	environment_example_results as _environment_example_results,
)
from .runner_process import _error_result, _snapshot_candidate_identity
from .runner_python_checks import _run_python_snapshot_checks
from .runner_python_scope import python_scope as _python_scope
from .runner_snapshot_errors import _record_snapshot_failure, _record_workspace_failure
from .runner_web import _web_check_results
from .staged_baseline import reuse_results, staged_baseline


def _load_snapshot_manifest(root: Path, results: _OperationResults) -> Manifest | None:
	try:
		operation = current_operation()
		if operation is None:
			manifest = load_manifest(root)
		else:
			with operation.stage("manifest.contract", "staged quality-gate.toml", check=True):
				manifest = load_manifest(root)
				operation.configure_budget(
					manifest.repository.gate_timeout_seconds,
					manifest.repository.command_timeout_seconds,
				)
	except ValidationError as error:
		operation = current_operation()
		if operation is not None:
			operation.mark_incomplete(
				"manifest.contract",
				"invalid staged manifest prevented the remaining checks",
			)
		results.append(_error_result(_manifest_error(error)))
		return None
	results.manifest = manifest
	return manifest


def _append_snapshot_baseline_checks(
	root: Path,
	manifest: Manifest,
	results: _OperationResults,
	*,
	repository_root: Path | None,
) -> None:
	results.append(
		operations.observe_check(
			"manifest.documents",
			"staged required documents",
			lambda: runner_process.required_documents_result(root, manifest),
		)
	)
	results.extend(
		[
			*integrity.git_integrity_results(root, manifest),
			operations.observe_check(
				"repository.workflow",
				"staged GitHub workflow files",
				lambda: integrity.workflow_result(
					root,
					manifest,
					repository_root=repository_root or root,
				),
			),
		]
	)
	results.extend(runner_web.web_budget_results(root, manifest))


def _environment(
	root: Path,
	manifest: Manifest,
	repository_root: Path | None,
	mode: str,
	policy_release: str | None,
) -> PreparedEnvironment:
	if _proof(mode) and not manifest.documentation and policy_release is None:
		return prepare_policy(root, manifest)
	if policy_release is not None:
		return prepare_bootstrap(
			root,
			policy_release=policy_release,
			repository_root=repository_root or root,
		)
	return launcher.prepare(root, repository_root=repository_root or root)


def _prepare_snapshot_environment(
	root: Path,
	manifest: Manifest,
	results: _OperationResults,
	*,
	repository_root: Path | None,
	mode: Literal["check", "audit", "product"],
	policy_release: str | None,
) -> tuple[list[PythonComponent], PreparedEnvironment] | None:
	try:
		components = load_components(root)
		operation = current_operation()
		if operation is not None:
			operation.plan_checks(_planned_check_scopes(root, manifest, components, mode))

		if operation is None:
			prepared = _environment(root, manifest, repository_root, mode, policy_release)
		else:
			with operation.stage(
				"policy.cache-validation",
				"selected immutable policy release and component runtime caches",
			):
				prepared = _environment(root, manifest, repository_root, mode, policy_release)
		operation = current_operation()
		if operation is not None:
			operation.plan_checks(
				_planned_check_scopes(root, manifest, components, mode, prepared=prepared)
			)
		return components, prepared
	except QualityGateError as error:
		operation = current_operation()
		if operation is not None:
			operation.mark_incomplete(
				"policy.cache-validation",
				"policy or runtime preparation prevented the remaining checks",
			)
		results.append(_error_result(error))
	except (DistributionError, RuntimeUnavailable, OSError) as error:
		operation = current_operation()
		if operation is not None:
			operation.mark_incomplete(
				"policy.cache-validation",
				"policy or runtime preparation prevented the remaining checks",
			)
		results.append(
			_error_result(
				QualityGateError(
					str(error),
					check_id="runtime.policy",
					exit_code=EXIT_UNCHECKED,
					recovery_action="run sync and setup, then retry the quality gate",
				)
			)
		)
	return None


def _append_snapshot_secret_checks(
	root: Path,
	manifest: Manifest,
	prepared: PreparedEnvironment,
	results: _OperationResults,
	*,
	repository_root: Path | None,
	base: str | None,
	head: str | None,
	mode: Literal["check", "audit", "product"],
) -> None:
	operation = current_operation()
	if operation is None:
		history_base, history_head = runner_process._ci_history_refs(base, head)
	else:
		with operation.stage("history.refs", "requested CI base and candidate references"):
			history_base, history_head = runner_process._ci_history_refs(base, head)
	results.append(
		operations.observe_check(
			"secrets.candidate",
			"staged candidate tree",
			lambda: secrets.secret_candidate_result(root, manifest, prepared),
			process_required=True,
		)
	)
	if mode in ("audit", "product"):
		results.append(
			operations.observe_check(
				"secrets.audit",
				"all reachable Git history",
				lambda: secrets.secret_audit_result(
					repository_root or root, manifest, prepared, candidate=root
				),
				process_required=True,
			)
		)
		return
	results.append(
		operations.observe_check(
			"secrets.history",
			"requested base-to-head Git range",
			lambda: secrets.secret_history_result(
				repository_root or root,
				manifest,
				prepared,
				candidate=root,
				base=history_base,
				head=history_head,
			),
			process_required=True,
		)
	)


def _append_python_snapshot_checks(
	root: Path,
	manifest: Manifest,
	components: list[PythonComponent],
	prepared: PreparedEnvironment,
	results: _OperationResults,
	deadline: float,
) -> None:
	if not components:
		results.append(
			CheckResult(
				check_id="python.components",
				status=Status.NOT_APPLICABLE,
				summary="no Python component is declared",
				recovery_action="declare a Python component if Python checks apply",
			)
		)
		return
	try:
		run_results = _run_python_snapshot_checks(
			root, manifest, components, prepared, deadline=deadline
		)
	except QualityGateError as error:
		operation = current_operation()
		if operation is not None:
			operation.mark_incomplete(
				"python.checks",
				"Python verification preparation prevented the remaining component checks",
			)
		results.append(_error_result(error))
		return
	except (DistributionError, RuntimeUnavailable, OSError) as error:
		operation = current_operation()
		if operation is not None:
			operation.mark_incomplete(
				"python.checks",
				"Python verification preparation prevented the remaining component checks",
			)
		results.append(
			_error_result(
				QualityGateError(
					str(error),
					check_id="runtime.policy",
					exit_code=EXIT_UNCHECKED,
					recovery_action="run sync and setup, then retry the quality gate",
				)
			)
		)
		return
	results.extend(run_results)


def _proof(mode: str) -> tuple[Inputs, Plan] | None:
	return verified_plan.get() if mode == "check" else None


def _planned_inputs(
	manifest: Manifest, mode: str, *, local: bool
) -> tuple[Inputs | None, Plan | None]:
	operation = current_operation()
	proof = _proof(mode)
	index = operation.captured_index if operation else None
	if proof:
		if (
			not operation
			or not index
			or candidate_inputs(operation.root, manifest, index=index) != proof[0]
		):
			raise SnapshotError("verified CI plan does not match the captured index")
		return None, proof[1]
	if (
		local
		and operation
		and index
		and manifest.python
		and mode == "check"
		and not queue_admission.running_in_ci()
	):
		return candidate_inputs(operation.root, manifest, index=index), None
	return None, None


def _check_snapshot(
	actual_root: Path,
	*,
	verbose: bool = False,
	repository_root: Path | None = None,
	base: str | None = None,
	head: str | None = None,
	mode: Literal["check", "audit", "product"] = "check",
	policy_release: str | None = None,
) -> Verdict:
	actual_root = actual_root.resolve()
	results = _OperationResults(actual_root)
	manifest = _load_snapshot_manifest(actual_root, results)
	if manifest is None:
		return Verdict(tuple(results))
	results.extend(_environment_example_results(actual_root, manifest))
	python_scope = _python_scope(actual_root, manifest, results)
	_append_snapshot_baseline_checks(
		actual_root,
		manifest,
		results,
		repository_root=repository_root,
	)
	inputs, plan = _planned_inputs(manifest, mode, local=not (base or head or policy_release))
	prepared_snapshot = _prepare_snapshot_environment(
		actual_root,
		manifest,
		results,
		repository_root=repository_root,
		mode=mode,
		policy_release=policy_release,
	)
	if prepared_snapshot is None:
		return Verdict(tuple(results))
	if manifest.python and python_scope is None:
		return Verdict(tuple(results))
	if python_scope is not None:
		prepared_snapshot = (
			[
				replace(component, analysis_targets=python_scope.targets(index))
				for index, component in enumerate(prepared_snapshot[0])
			],
			prepared_snapshot[1],
		)
	components, prepared = prepared_snapshot
	from ..checks.documentation_tooling import bind_documentation_runtimes

	results.extend(
		integrity.documentation_results(
			actual_root,
			bind_documentation_runtimes(manifest, prepared),
			repository_root=repository_root or actual_root,
		)
	)
	_append_snapshot_secret_checks(
		actual_root,
		manifest,
		prepared,
		results,
		repository_root=repository_root,
		base=base,
		head=head,
		mode=mode,
	)
	operation = current_operation()
	deadline = (
		operation.deadline
		if operation is not None
		else time.monotonic() + manifest.repository.gate_timeout_seconds
	)
	results.extend(_web_check_results(actual_root, manifest, prepared, results, deadline=deadline))
	baseline = staged_baseline(operation, inputs, prepared) if inputs and operation else None
	reused = baseline.lookup(operation) if baseline and operation else []
	if plan and plan.selection == "markdown" and components:
		from .runner_python_checks import markdown_results

		markdown_results(results, actual_root, components, prepared)
		return Verdict(tuple(results))
	if plan and operation:
		reused = reuse_results(operation, prepared, plan.duration_ms, f"Actions:{plan.run}")
	if reused:
		results.extend(reused)
		return Verdict(tuple(results))
	if components:
		_progress("Python: fresh; full route or no compatible verified baseline")
	_append_python_snapshot_checks(actual_root, manifest, components, prepared, results, deadline)
	if baseline and operation and all(item.intact() for item in prepared.runtimes):
		operation.baseline = baseline
	return Verdict(tuple(results))


def check(
	root: Path | None = None,
	*,
	verbose: bool = False,
	base: str | None = None,
	head: str | None = None,
	profile: bool = False,
) -> Verdict:
	"""Run the complete quality contract against the exact staged candidate."""
	verdict = _run_snapshot(
		root,
		verbose=verbose,
		base=base,
		head=head,
		mode="check",
		profile=profile,
	)
	emit(render(verdict, verbose=verbose, profile=profile))
	return verdict


def _run_candidate_checks(
	operation: GateOperation,
	snapshot: CandidateSnapshot,
	snapshot_lifetime: ExitStack,
	*,
	verbose: bool,
	base: str | None,
	head: str | None,
	mode: Literal["check", "audit", "product"],
	policy_release: str | None,
) -> None:
	with operation.stage(
		"candidate.checks",
		"checks declared by the staged candidate manifest",
	):
		verdict = _check_snapshot(
			snapshot.root,
			verbose=verbose,
			repository_root=operation.root,
			base=base,
			head=head,
			mode=mode,
			policy_release=policy_release,
		)
	for result in verdict.results:
		operation.record_unmeasured_result(result)
	with operation.stage(
		"candidate.snapshot-validation",
		"staged Git index remained stable through checks",
	):
		snapshot_lifetime.close()


def _execute_snapshot_operation(
	operation: GateOperation,
	actual_root: Path | None,
	*,
	verbose: bool,
	base: str | None,
	head: str | None,
	mode: Literal["check", "audit", "product"],
	policy_release: str | None,
) -> None:
	with operation.stage(
		"repository.root",
		"explicit repository path" if actual_root is not None else "Git repository root",
		process_required=actual_root is None,
	):
		resolved_root = runner_domain.repository_root(actual_root)
	operation.set_repository_root(resolved_root)
	with operation.stage(
		"manifest.budget",
		"staged repository timeout defaults",
		process_required=True,
	):
		runner_process._configure_operation_budget(resolved_root, operation)
	with ExitStack() as owned_workspaces:
		with operation.stage(
			"temporary.workspace",
			"repository-local or private system temporary workspace",
		):
			owned_workspaces.enter_context(
				temp_workspace.temporary_workspace(
					resolved_root,
					workspace_registered=operation.register_workspace,
					cleanup_owner=operation.handoff_workspace,
					deadline=operation.deadline,
				)
			)
		snapshot_lifetime = ExitStack()
		owned_workspaces.enter_context(snapshot_lifetime)
		with operation.stage(
			"candidate.snapshot",
			"staged Git index and blob materialization",
		):
			snapshot = snapshot_lifetime.enter_context(
				snapshots.candidate_snapshot(
					resolved_root,
					timeout_seconds=operation.command_timeout_seconds,
					deadline=operation.deadline,
					register_cleanup=operation.register_cleanup,
				)
			)
		operation.candidate = _snapshot_candidate_identity(snapshot)
		operation.captured_index = getattr(snapshot, "captured_index", None)
		_progress(f"candidate: {operation.candidate}; plan: repository, documentation, secrets")
		operation.scope = "staged Git index; checks declared by the candidate manifest"
		_run_candidate_checks(
			operation,
			snapshot,
			snapshot_lifetime,
			verbose=verbose,
			base=base,
			head=head,
			mode=mode,
			policy_release=policy_release,
		)


def _run_snapshot_operation(
	operation: GateOperation,
	actual_root: Path | None,
	*,
	verbose: bool,
	base: str | None,
	head: str | None,
	mode: Literal["check", "audit", "product"],
	policy_release: str | None,
) -> None:
	try:
		_execute_snapshot_operation(
			operation,
			actual_root,
			verbose=verbose,
			base=base,
			head=head,
			mode=mode,
			policy_release=policy_release,
		)
	except SnapshotError as error:
		_record_snapshot_failure(operation, error, mode)
	except TemporaryWorkspaceError as error:
		_record_workspace_failure(operation, error)
	except QualityGateError as error:
		operation.mark_incomplete(
			operation.current_stage or "preparation",
			"a required preparation stage prevented the quality checks",
		)
		operation.record_unmeasured_result(_error_result(error))


def _record_admission_failure(
	operation: GateOperation | None,
	error: AdmissionError,
	*,
	wait_ms: int | None,
) -> Verdict:
	quality_error = QualityGateError(
		str(error),
		check_id="runtime.admission",
		exit_code=EXIT_UNCHECKED,
		recovery_action=error.recovery_action,
	)
	if operation is not None and operation.finalized:
		operation.mark_incomplete(
			"runtime.admission",
			"machine-local Gate admission could not be released cleanly",
		)
		operation.record_unmeasured_result(
			_error_result(quality_error), scope="machine-local Gate admission"
		)
		return operation.verdict()
	return Verdict((_error_result(quality_error),), admission_wait_ms=wait_ms)


def _run_snapshot(
	actual_root: Path | None,
	*,
	verbose: bool = False,
	base: str | None = None,
	head: str | None = None,
	mode: Literal["check", "audit", "product"] = "check",
	policy_release: str | None = None,
	profile: bool = False,
) -> Verdict:
	"""Run one candidate snapshot and convert snapshot failures to a verdict."""
	_progress("this check may take a long time; wait for completion without polling.")
	operation: GateOperation | None = None
	local = not queue_admission.running_in_ci()
	queued_at = time.monotonic()
	try:
		admission = queue_admission.gate_admission() if local else nullcontext()
		with admission:
			wait_ms = int((time.monotonic() - queued_at) * 1000) if local else None
			operation = GateOperation(
				actual_root or Path.cwd(), mode, profile=profile, admission_wait_ms=wait_ms
			)
			with operation:
				_run_snapshot_operation(
					operation,
					actual_root,
					verbose=verbose,
					base=base,
					head=head,
					mode=mode,
					policy_release=policy_release,
				)
	except AdmissionError as error:
		_progress("admission incomplete; candidate checks not started; see recovery")

		wait_ms = (
			int((time.monotonic() - queued_at) * 1000) if local and operation is None else None
		)
		return _record_admission_failure(operation, error, wait_ms=wait_ms)
	if operation is None:
		raise RuntimeError("Gate operation was not initialized")
	verdict = operation.verdict()
	if operation.baseline:
		operation.baseline.publish(verdict)
	return verdict


def bootstrap_check(
	root: Path,
	*,
	policy_release: str,
	base: str | None = None,
	head: str | None = None,
) -> Verdict:
	"""Run the current checkout against a previous immutable policy release."""
	verdict = _run_snapshot(
		root,
		base=base,
		head=head,
		policy_release=policy_release,
	)
	emit(render(verdict, telemetry=True))
	return verdict


def audit(root: Path | None = None, *, verbose: bool = False) -> Verdict:
	"""Run every implemented domain and an explicit full-history secret audit."""
	verdict = _run_snapshot(
		root,
		verbose=verbose,
		mode="audit",
	)
	emit(render(verdict, verbose=verbose, telemetry=True))
	return verdict


def bootstrap_audit(
	root: Path,
	*,
	policy_release: str,
	verbose: bool = False,
) -> Verdict:
	"""Audit one candidate using an explicitly selected immutable policy release."""
	verdict = _run_snapshot(
		root,
		verbose=verbose,
		mode="audit",
		policy_release=policy_release,
	)
	emit(render(verdict, verbose=verbose, telemetry=True))
	return verdict


def bootstrap_product_audit(root: Path, *, policy_release: str, verbose: bool = False) -> Verdict:
	"""Check an installed product and all reachable history without release readiness."""
	verdict = _run_snapshot(root, verbose=verbose, mode="product", policy_release=policy_release)
	emit(render(verdict, verbose=verbose, telemetry=True))
	return verdict
