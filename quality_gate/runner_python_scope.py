"""Account for every Python input in an immutable staged candidate."""

from __future__ import annotations

import stat

from . import runner as _runner
from .edit_protocol import EditError
from .edit_type_inputs import assert_deadline
from .path_safety import is_link_or_reparse
from .python_scope import PythonScope, resolve_scope


def _python_paths(root: _runner.Path, deadline: float) -> tuple[str, ...]:
	"""Inventory candidate paths without importing or reading source contents."""
	from . import snapshot

	root = root.resolve()
	paths: list[str] = []
	pending = [root]
	path_bytes = 0
	while pending:
		assert_deadline(deadline)
		directory = pending.pop()
		for child in directory.iterdir():
			assert_deadline(deadline)
			relative = child.relative_to(root).as_posix()
			size = len(relative.encode("utf-8"))
			path_bytes += size
			if size > snapshot._MAX_INDEX_PATH_BYTES or path_bytes > snapshot._MAX_DISCOVERY_BYTES:
				raise EditError("limits")
			metadata = child.lstat()
			if is_link_or_reparse(metadata):
				if child.suffix.casefold() in {".py", ".pyi"} or not _safe_non_python_file_link(
					root, child
				):
					raise EditError("unsafe_path")
				continue
			if stat.S_ISDIR(metadata.st_mode):
				pending.append(child)
			elif stat.S_ISREG(metadata.st_mode):
				if child.suffix.casefold() in {".py", ".pyi"}:
					paths.append(relative)
			else:
				raise EditError("unsafe_path")
	return tuple(sorted(paths))


def _safe_non_python_file_link(root: _runner.Path, link: _runner.Path) -> bool:
	try:
		resolved_root = root.resolve(strict=True)
		resolved_target = link.resolve(strict=True)
		return (
			resolved_target.is_relative_to(resolved_root)
			and resolved_target.is_file()
			and not resolved_target.is_symlink()
		)
	except (OSError, RuntimeError, ValueError):
		return False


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
		paths = _python_paths(root, deadline)
		scope = resolve_scope(manifest, paths)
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
