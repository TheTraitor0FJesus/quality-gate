"""Account for every Python input in an immutable staged candidate."""

from __future__ import annotations

import stat
import time
from pathlib import Path

from ..core.contracts import CheckResult, Finding, Manifest, Status, ValidationError
from ..core.edit_protocol import EditError
from ..core.path_safety import is_symlink
from ..core.python_scope import PythonScope, resolve_scope
from ..environments.edit_type_inputs import assert_deadline
from ..process import snapshot
from ..process.operation import current_operation
from .runner_domain import _OperationResults


def _python_paths(root: Path, deadline: float) -> tuple[str, ...]:
	"""Inventory candidate paths without importing or reading source contents."""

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
			if is_symlink(metadata):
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


def _safe_non_python_file_link(root: Path, link: Path) -> bool:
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


def python_scope(root: Path, manifest: Manifest, results: _OperationResults) -> PythonScope | None:
	check_id = "repository.python_analysis_scope"
	if not manifest.python:
		results.append(
			CheckResult(
				check_id,
				Status.NOT_APPLICABLE,
				"no Python components declared",
				recovery_action="declare components when Python analysis applies",
			)
		)
		return None
	try:
		operation = current_operation()
		deadline = (
			operation.deadline
			if operation is not None
			else time.monotonic() + manifest.repository.gate_timeout_seconds
		)
		paths = _python_paths(root, deadline)
		scope = resolve_scope(manifest, paths)
	except (EditError, OSError, ValidationError):
		results.append(
			CheckResult(
				check_id,
				Status.UNCHECKED,
				"Python ownership inventory is incomplete",
				recovery_action="restore bounded inputs and valid declarations, then retry",
			)
		)
		return None
	findings = tuple(
		Finding(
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
			CheckResult(
				"repository.python_analysis_exclusions",
				Status.NOT_APPLICABLE,
				"reasoned Python exclusions are not verified",
				tuple(
					Finding(path, message=f"excluded by {name}: {reasons[name]}")
					for path, name in scope.excluded
				),
				recovery_action="review exclusions before treating these files as analyzed",
			)
		)
	results.append(
		CheckResult(
			check_id,
			Status.FAILED if findings else Status.WAIVED if waived else Status.PASSED,
			f"Python ownership resolved; {len(scope.excluded)} excluded files are not verified",
			findings,
			recovery_action="resolve Python ownership findings" if findings else None,
			waiver_target=f"{scope.issues[0].path}::{scope.issues[0].kind}" if waived else None,
			profile_details=tuple(f"{path}: excluded by {name}" for path, name in scope.excluded),
		)
	)
	return scope
