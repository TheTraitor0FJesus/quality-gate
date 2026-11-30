"""Account for every Python input in an immutable staged candidate."""

from __future__ import annotations

from . import runner as _runner
from .edit_protocol import EditError
from .edit_type_inputs import inventory
from .python_scope import PythonScope, resolve_scope


def python_scope(
	root: _runner.Path, manifest: _runner.Manifest, results: _runner._OperationResults
) -> PythonScope | None:
	check_id = "repository.python_analysis_scope"
	if not manifest.python:
		results.append(
			_runner.CheckResult(
				check_id,
				_runner.Status.NOT_APPLICABLE,
				"no Python components declared",
				recovery_action="declare components when Python analysis applies",
			)
		)
		return None
	try:
		operation = _runner.current_operation()
		deadline = (
			operation.deadline
			if operation is not None
			else _runner.time.monotonic() + manifest.repository.gate_timeout_seconds
		)
		sources, _directories = inventory(
			root, ".", managed=True, deadline=deadline, candidate=True
		)
		scope = resolve_scope(manifest, (source.path for source in sources))
	except (EditError, OSError, _runner.ValidationError):
		results.append(
			_runner.CheckResult(
				check_id,
				_runner.Status.UNCHECKED,
				"Python ownership inventory is incomplete",
				recovery_action="restore bounded inputs and valid declarations, then retry",
			)
		)
		return None
	findings = tuple(
		_runner.Finding(
			item.path,
			message=item.kind,
			action="declare exactly one analysis owner or a reasoned exclusion",
		)
		for item in scope.issues
		if manifest.resolve_waiver(check_id, f"{item.path}::{item.kind}") is None
	)
	waived = bool(scope.issues) and not findings
	if scope.excluded:
		reasons = {item.name: item.reason for item in manifest.python_scope_exclusions}
		results.append(
			_runner.CheckResult(
				"repository.python_analysis_exclusions",
				_runner.Status.NOT_APPLICABLE,
				"reasoned Python exclusions are not verified",
				tuple(
					_runner.Finding(path, message=f"excluded by {name}: {reasons[name]}")
					for path, name in scope.excluded
				),
				recovery_action="review exclusions before treating these files as analyzed",
			)
		)
	results.append(
		_runner.CheckResult(
			check_id,
			_runner.Status.FAILED
			if findings
			else _runner.Status.WAIVED
			if waived
			else _runner.Status.PASSED,
			f"Python ownership resolved; {len(scope.excluded)} excluded files are not verified",
			findings,
			recovery_action="resolve Python ownership findings" if findings else None,
			waiver_target=f"{scope.issues[0].path}::{scope.issues[0].kind}" if waived else None,
			profile_details=tuple(f"{path}: excluded by {name}" for path, name in scope.excluded),
		)
	)
	return scope
