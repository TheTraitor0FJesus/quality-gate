from __future__ import annotations

import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from ..core.contracts import (
	MAX_TELEMETRY_TEXT,
	CheckResult,
	Finding,
	Manifest,
	Status,
	ValidationError,
	load_manifest,
)
from ..core.edit_protocol import EditError
from ..environments import launcher, probe_environment
from ..environments.launcher import PreparedEnvironment
from ..environments.probe_environment import _safe_environment
from ..environments.runtime import runtime_users
from ..process import operation as operations
from ..process.operation import GateOperation, current_operation
from ..process.snapshot import SnapshotError
from . import runner_domain, runner_process, runner_python_tools
from .runner_dependencies import _dependency_hygiene_result
from .runner_domain import (
	EXIT_UNCHECKED,
	PythonComponent,
	QualityGateError,
	_manifest_error,
	_OperationResults,
	emit,
	load_components,
	relative_path,
)
from .runner_process import _error_result, _remaining, _ruff_environment, _runtime_python
from .runner_python_tools import (
	PythonToolTimeoutError,
	_command_error,
	_command_results,
	_execute_commands,
	_mark_component_checks_not_run,
	run_python_tool,
)
from .runner_web import _fixed_check_result

if TYPE_CHECKING:
	from .runner_ruff_evidence import LookupStats

_RUFF_COMMAND_PAIR_SIZE = 2


def _append_missing_component_check(
	results: _OperationResults, context: _PythonCheckContext
) -> None:
	check_id = f"python.component_{context.component_index}.path"
	component_scope = context.component.path.relative_to(context.root).as_posix()
	missing_component = CheckResult(
		check_id=check_id,
		status=Status.UNCHECKED,
		summary="Python component path is unavailable",
		findings=(
			Finding(
				path=component_scope,
				message="declared component path does not exist",
				action="restore the declared component path",
			),
		),
		recovery_action="restore the declared component path and retry the quality gate",
	)
	results.append(
		operations.observe_check(
			check_id,
			component_scope,
			_fixed_check_result(missing_component),
		)
	)
	results.append(context.dependency_result())
	_mark_component_checks_not_run(
		results,
		context.component,
		context.component_index,
		context.prepared,
		"declared component path is unavailable",
	)


def _append_missing_test_path_checks(
	results: _OperationResults,
	root: Path,
	component: PythonComponent,
	component_index: int,
) -> None:
	for missing_index, missing_path in enumerate(component.missing_test_paths, start=1):
		check_id = f"python.component_{component_index}.test_path_{missing_index}"
		missing_test_path = CheckResult(
			check_id=check_id,
			status=Status.UNCHECKED,
			summary="declared test path is unavailable",
			findings=(
				Finding(
					path=missing_path.relative_to(root).as_posix(),
					message="declared test path does not exist",
					action="restore the declared test path",
				),
			),
			recovery_action="restore the declared test path and retry the quality gate",
		)
		results.append(
			operations.observe_check(
				check_id,
				missing_path.relative_to(root).as_posix(),
				_fixed_check_result(missing_test_path),
			)
		)


def _append_unavailable_runtime_checks(
	results: _OperationResults,
	context: _PythonCheckContext,
	error: QualityGateError,
) -> None:
	results.append(_error_result(error))
	results.append(context.dependency_result())
	_mark_component_checks_not_run(
		results,
		context.component,
		context.component_index,
		context.prepared,
		"component runtime is unavailable",
	)


def _record_evidence_lookup(
	operation: GateOperation,
	check_id: str,
	lookup: LookupStats,
	*,
	lookup_ms: int | None = None,
	validation_ms: int,
	reused_only: bool,
) -> None:
	"""Attach shared lookup cost without claiming that a cached format process ran."""
	timing = operation.check_timings.get(check_id)
	if timing is None:
		return
	reason = "file-local results reused; no format process" if reused_only else timing.reason
	producer = lookup.slowest_producer
	if producer is None:
		raise ValueError("reused Ruff results require original producer metadata")
	operation.check_timings[check_id] = replace(
		timing,
		lookup_ms=lookup_ms,
		validation_ms=validation_ms,
		disposition="reused" if reused_only else timing.disposition,
		reason=f"{reason}; original metadata identifies the slowest producer operation".lstrip(
			"; "
		)[:MAX_TELEMETRY_TEXT],
		original_elapsed_ms=producer.duration_ms,
		original_operation_id=f"{producer.operation}@{producer.started_at}",
	)


def _full_ruff_result(
	context: _PythonCheckContext,
	environment: dict[str, str],
	specification: tuple[str, list[str], int],
) -> CheckResult:
	check_id, command, timeout = specification
	errors: list[QualityGateError] = []
	try:
		run_python_tool(
			[*command, "--no-cache"],
			context.root,
			_ruff_environment(environment),
			timeout=_remaining(context.deadline, min(timeout, context.component.timeout_seconds)),
		)
	except QualityGateError as error:
		errors.append(_command_error(check_id, error))
	except PythonToolTimeoutError as error:
		operation = current_operation()
		if operation is not None:
			operation.record_result(
				_command_results([check_id], [_command_error(check_id, error.failure)], {})[0]
			)
		raise
	return _command_results([check_id], errors, {})[0]


def _run_ruff_with_evidence(
	results: _OperationResults,
	context: _PythonCheckContext,
	python: Path,
	environment: dict[str, str],
	commands: list[tuple[str, list[str], int]],
) -> list[tuple[str, list[str], int]]:
	"""Use per-file results only when the provider proves current eligibility."""
	operation = current_operation()
	if operation is None or operation.mode != "check" or len(commands) < _RUFF_COMMAND_PAIR_SIZE:
		return commands
	check_id = f"python.component_{context.component_index}.ruff"
	format_id = f"python.component_{context.component_index}.format"
	if commands[0][0] != check_id or commands[1][0] != format_id:
		return commands
	from .runner_ruff import prepare_ruff_evidence

	scope = results.scope_for(check_id)
	try:
		with operation.stage(f"{check_id}.evidence-readiness", scope):
			evidence = prepare_ruff_evidence(
				context.root,
				operation.root,
				context.component,
				context.prepared,
				python,
				context.component_index,
				environment,
				context.deadline,
				min(
					context.component.timeout_seconds,
					context.manifest.repository.command_timeout_seconds,
				),
			)
	except (OSError, ValueError, EditError, SnapshotError):
		return commands
	if evidence is None:
		return commands
	lint = operations.observe_check(
		check_id,
		scope,
		lambda: evidence.lint_checked(lambda: _full_ruff_result(context, environment, commands[0])),
		process_required=True,
	)
	if evidence.cached:
		_record_evidence_lookup(
			operation,
			check_id,
			evidence.lookup,
			lookup_ms=evidence.lookup.lookup_ms,
			validation_ms=evidence.lint_validation_ms,
			reused_only=False,
		)
		lint = operation.record_result(lint)
	results.append(lint)
	if not evidence.lint_complete:
		return commands[1:]
	format_result = operations.observe_check(
		format_id,
		results.scope_for(format_id),
		lambda: evidence.format_checked(
			lambda: _full_ruff_result(context, environment, commands[1])
		),
		process_required=True,
	)
	if evidence.cached:
		_record_evidence_lookup(
			operation,
			format_id,
			evidence.lookup,
			validation_ms=evidence.format_validation_ms,
			reused_only=not evidence.targets
			and format_result.status in {Status.PASSED, Status.FAILED},
		)
		format_result = operation.record_result(format_result)
	results.append(format_result)
	return commands[_RUFF_COMMAND_PAIR_SIZE:]


def _run_ready_python_component_checks(
	results: _OperationResults,
	context: _PythonCheckContext,
	python_executable: Path,
	environment: dict[str, str],
) -> tuple[list[str], list[QualityGateError], dict[str, str]]:
	results.append(context.dependency_result(python_executable))
	component = context.component
	if component.analysis_targets == ():
		for suffix in ("ruff", "format", *(("mypy",) if component.typecheck else ())):
			results.append(
				CheckResult(
					f"python.component_{context.component_index}.{suffix}",
					Status.NOT_APPLICABLE,
					"no owned Python analysis files remain",
					recovery_action="review declared exclusions; excluded files are not verified",
				)
			)
		return [], [], {}
	try:
		commands = runner_python_tools._component_commands(
			context.root,
			context.manifest,
			component,
			context.prepared,
			context.component_index,
			python_executable,
		)
	except (EditError, OSError, ValueError):
		results.append(
			CheckResult(
				f"python.component_{context.component_index}.mypy",
				Status.UNCHECKED,
				"Python import layout is unavailable or ambiguous",
				recovery_action="restore a supported unambiguous import layout and retry",
			)
		)
		commands = runner_python_tools._component_commands(
			context.root,
			context.manifest,
			replace(component, typecheck=False),
			context.prepared,
			context.component_index,
			python_executable,
		)
	commands = _run_ruff_with_evidence(results, context, python_executable, environment, commands)
	return _execute_commands(
		context.root,
		environment,
		commands,
		component.timeout_seconds,
		context.deadline,
		prepared=context.prepared,
		component=component,
		component_index=context.component_index,
		manifest=context.manifest,
	)


def _run_python_component_checks(
	results: _OperationResults,
	context: _PythonCheckContext,
	environment: dict[str, str],
) -> tuple[list[str], list[QualityGateError], dict[str, str]]:
	if not context.component.path_exists:
		_append_missing_component_check(results, context)
		return [], [], {}
	_append_missing_test_path_checks(
		results, context.root, context.component, context.component_index
	)
	try:
		python_executable = _runtime_python(context.prepared, context.component_index)
	except QualityGateError as error:
		_append_unavailable_runtime_checks(results, context, error)
		return [], [], {}
	return _run_ready_python_component_checks(results, context, python_executable, environment)


def _append_not_applicable_python_checks(
	results: _OperationResults,
	components: list[PythonComponent],
	prepared: PreparedEnvironment,
) -> None:
	for component_index, component in enumerate(components, start=1):
		if not component.typecheck:
			results.append(
				CheckResult(
					check_id=f"python.component_{component_index}.mypy",
					status=Status.NOT_APPLICABLE,
					summary="typing is explicitly disabled by the component contract",
					recovery_action="enable typecheck when component typing is required",
				)
			)


def _run_python_checks(
	actual_root: Path,
	manifest: Manifest,
	components: list[PythonComponent],
	prepared: PreparedEnvironment,
	*,
	deadline: float,
) -> list[CheckResult]:
	results = _OperationResults(actual_root)
	results.manifest = manifest
	with probe_environment.temporary_directory(actual_root) as temporary_path:
		environment = _safe_environment(temporary_path)
		environment["QUALITY_GATE_POLICY_ROOT"] = str(prepared.policy_root)
		temporary_root = Path(temporary_path)
		for component_index, component in enumerate(components, start=1):
			context = _PythonCheckContext(
				actual_root,
				manifest,
				component,
				prepared,
				component_index,
				temporary_root / f"deptry-{component_index}.json",
				deadline,
			)
			component_executed, component_errors, component_outputs = _run_python_component_checks(
				results,
				context,
				environment,
			)
			results.extend(
				_command_results(component_executed, component_errors, component_outputs)
			)
	_append_not_applicable_python_checks(results, components, prepared)
	return results


@runtime_users()
def format_paths(root: Path | None, paths: tuple[str, ...]) -> None:
	"""Format only the explicit Python paths with the pinned Ruff release."""
	actual_root = runner_domain.repository_root(root)
	try:
		manifest = load_manifest(actual_root)
		components = load_components(actual_root)
	except ValidationError as error:
		raise _manifest_error(error) from error
	if not components:
		raise QualityGateError(
			"no Python component is declared",
			check_id="python.components",
			exit_code=EXIT_UNCHECKED,
			recovery_action="declare a Python component before formatting Python files",
		)
	prepared = launcher.prepare(actual_root)
	deadline = time.monotonic() + manifest.repository.gate_timeout_seconds
	selected: dict[int, list[str]] = {}
	for raw_path in paths:
		candidate = relative_path(actual_root, raw_path, "format path")
		if not candidate.exists():
			raise QualityGateError(
				f"format path does not exist: {raw_path}",
				check_id="python.format",
				exit_code=EXIT_UNCHECKED,
				recovery_action=f"restore {raw_path} and retry format",
			)
		for index, component in enumerate(components):
			if candidate == component.path or component.path in candidate.parents:
				selected.setdefault(index, []).append(str(candidate.relative_to(actual_root)))
				break
		else:
			raise QualityGateError(
				f"format path is outside every Python component: {raw_path}",
				check_id="python.format",
				exit_code=EXIT_UNCHECKED,
				recovery_action="format only paths declared by a Python component",
			)
	with probe_environment.temporary_directory(actual_root) as temporary_path:
		environment = _safe_environment(temporary_path)
		format_errors: list[QualityGateError] = []
		for index, explicit_paths in selected.items():
			python_executable = _runtime_python(prepared, index + 1)
			try:
				runner_process.run(
					[
						*runner_process._tool_command(prepared, python_executable, "ruff"),
						"format",
						"--config",
						str(prepared.policy_root / "quality_gate" / "policy" / "ruff.toml"),
						*explicit_paths,
					],
					actual_root,
					environment,
					timeout=_remaining(deadline, manifest.repository.command_timeout_seconds),
				)
			except QualityGateError as error:
				format_errors.append(error)
		if format_errors:
			raise QualityGateError(
				"\n".join(str(error) for error in format_errors),
				check_id="python.format",
				exit_code=(
					EXIT_UNCHECKED
					if any(error.exit_code == EXIT_UNCHECKED for error in format_errors)
					else 1
				),
				recovery_action="restore formatting verification and retry format",
			)

	emit("format: complete - stage the changes, then run check")


def markdown_results(
	results: _OperationResults,
	actual_root: Path,
	components: list[PythonComponent],
	prepared: PreparedEnvironment,
) -> None:
	from .staged_baseline import python_checks

	for index, component in enumerate(components, 1):
		if not component.path_exists:
			results.append(
				CheckResult(
					f"python.component_{index}.path",
					Status.UNCHECKED,
					"Python component path is unavailable",
					recovery_action="restore the component",
				)
			)
		_append_missing_test_path_checks(results, actual_root, component, index)
	for name in python_checks(prepared):
		results.append(
			CheckResult(
				name,
				Status.NOT_APPLICABLE,
				"Markdown-only rule: code checks not required",
				recovery_action="use full dispatch for fresh execution",
			)
		)


@dataclass(frozen=True, slots=True)
class _PythonCheckContext:
	"""Inputs shared by every outcome of one candidate component's checks."""

	root: Path
	manifest: Manifest
	component: PythonComponent
	prepared: PreparedEnvironment
	component_index: int
	report_path: Path
	deadline: float

	def dependency_result(self, python_executable: Path | None = None) -> CheckResult:
		return _dependency_hygiene_result(
			self.root,
			self.manifest,
			self.component,
			self.prepared,
			self.component_index,
			python_executable,
			self.report_path,
			self.deadline,
		)


def _run_python_snapshot_checks(
	actual_root: Path,
	manifest: Manifest,
	components: list[PythonComponent],
	prepared: PreparedEnvironment,
	*,
	deadline: float,
) -> list[CheckResult]:
	policy_path = prepared.policy_root / "quality_gate" / "policy"
	if not policy_path.is_dir():
		raise QualityGateError(
			"cached policy release has no policy directory",
			check_id="runtime.policy",
			exit_code=EXIT_UNCHECKED,
			recovery_action="sync a complete policy release and retry the quality gate",
		)
	return _run_python_checks(actual_root, manifest, components, prepared, deadline=deadline)
