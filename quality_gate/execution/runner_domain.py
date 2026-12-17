from __future__ import annotations

import locale
import logging
import re
import subprocess
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from ..core.contracts import CheckResult, Manifest, Status, ValidationError, load_manifest, redact
from ..core.contracts import PythonComponent as ManifestPythonComponent
from ..environments.launcher import PreparedEnvironment
from ..process.operation import current_operation, run_probe


def _component_check_index(parts: list[str], domain: str) -> int | None:
	if len(parts) < CHECK_ID_COMPONENT_PARTS:
		return None
	if parts[0] != domain or not parts[1].startswith("component_"):
		return None
	try:
		index = int(parts[1].removeprefix("component_")) - 1
	except ValueError:
		return None
	return index if index >= 0 else None


def _python_component_check_scope(
	root: Path, component: ManifestPythonComponent, suffix: str
) -> str:
	if suffix.startswith("test_path_"):
		try:
			missing_index = int(suffix.removeprefix("test_path_")) - 1
		except ValueError:
			missing_index = -1
		missing_paths = tuple(path for path in component.test_paths if not (root / path).exists())
		if 0 <= missing_index < len(missing_paths):
			return missing_paths[missing_index]
	if suffix == "deptry":
		return f"{component.path}; dependencies={','.join(component.dependency_inputs)}"
	return component.path


def _planned_check_scopes(
	root: Path,
	manifest: Manifest,
	components: list[PythonComponent],
	mode: Literal["check", "audit", "product"],
	*,
	prepared: PreparedEnvironment | None = None,
) -> tuple[tuple[str, str], ...]:
	scope_resolver = _OperationResults(root)
	scope_resolver.manifest = manifest
	checks: list[tuple[str, str]] = [
		*(
			(f"repository.documentation.{suffix}", "staged repository documentation")
			for suffix in ("links", "components", "reference", "examples", "publication")
		),
		("secrets.candidate", "staged candidate tree"),
		(
			("secrets.audit", "all reachable Git history")
			if mode in ("audit", "product")
			else ("secrets.history", "requested base-to-head Git range")
		),
	]
	for index, component in enumerate(manifest.web, start=1):
		for suffix in ("biome_lint", "biome_format"):
			check_id = f"web.component_{index}.{suffix}"
			checks.append((check_id, component.root))
	if not components:
		checks.append(("python.components", "declared Python components"))
	checks.extend(_planned_python_check_scopes(root, components, prepared))
	return tuple(
		(check_id, scope if scope else scope_resolver.scope_for(check_id))
		for check_id, scope in checks
	)


def _planned_python_check_scopes(
	root: Path,
	components: list[PythonComponent],
	prepared: PreparedEnvironment | None,
) -> list[tuple[str, str]]:
	checks: list[tuple[str, str]] = []
	for index, component in enumerate(components, start=1):
		prefix = f"python.component_{index}"
		component_scope = component.path.relative_to(root).as_posix()
		checks.append((f"{prefix}.environment_examples", component_scope))
		if not component.path_exists:
			checks.append((f"{prefix}.path", component_scope))
		for missing_index, path in enumerate(component.missing_test_paths, start=1):
			checks.append(
				(f"{prefix}.test_path_{missing_index}", path.relative_to(root).as_posix())
			)
		dependency_inputs = tuple(
			path.relative_to(root).as_posix() for path in component.dependency_inputs
		)
		checks.append(
			(f"{prefix}.deptry", f"{component_scope}; dependencies={','.join(dependency_inputs)}")
		)
		checks.extend(
			(
				(f"{prefix}.ruff", component_scope),
				(f"{prefix}.format", component_scope),
			)
		)
		if component.typecheck:
			checks.append((f"{prefix}.mypy", component_scope))
	return checks


def emit(message: str) -> None:
	sys.stdout.write(f"{message}\n")


def _progress(message: str) -> None:
	sys.stderr.write(f"QUALITY GATE: {message}\n")
	sys.stderr.flush()


def decode_subprocess_output(output: bytes | str | None) -> str:
	"""Decode subprocess output using UTF-8 or the current locale."""
	if output is None:
		return ""
	if isinstance(output, str):
		return output
	encodings = ["utf-8", locale.getpreferredencoding(False)]
	for encoding in dict.fromkeys(encodings):
		try:
			return output.decode(encoding)
		except UnicodeDecodeError:
			continue
	return output.decode("utf-8", errors="replace")


def _manifest_error(error: ValidationError) -> QualityGateError:
	return QualityGateError(
		f"{error.path}: {error.message}",
		check_id="manifest.contract",
		exit_code=2,
		recovery_action=f"correct {error.path} and run validate",
	)


def repository_root(root: Path | None) -> Path:
	if root is not None:
		return root.resolve()
	operation = current_operation()
	try:
		result = run_probe(
			["git", "rev-parse", "--show-toplevel"],
			timeout=None if operation is None else operation.command_timeout_seconds,
		)
	except (OSError, subprocess.TimeoutExpired) as error:
		raise QualityGateError(
			"Git could not identify the repository root.",
			check_id="runtime.repository",
			exit_code=EXIT_UNCHECKED,
			recovery_action="run the command inside a Git repository or pass --root",
		) from error
	if result.returncode:
		raise QualityGateError(
			"Run quality-gate inside a Git repository or pass --root.",
			check_id="runtime.repository",
			exit_code=2,
			recovery_action="run the command inside a Git repository or pass --root",
		)
	try:
		return Path(result.stdout.decode("utf-8").strip()).resolve()
	except (OSError, UnicodeError, RuntimeError) as error:
		raise QualityGateError(
			"Git returned an unusable repository root.",
			check_id="runtime.repository",
			exit_code=EXIT_UNCHECKED,
			recovery_action="run the command inside a Git repository or pass --root",
		) from error


def relative_path(root: Path, value: object, field: str) -> Path:
	if not isinstance(value, str) or not value:
		raise QualityGateError(
			f"{field} must be a non-empty relative path.",
			check_id="python.contract",
			exit_code=2,
			recovery_action=f"correct {field} and run validate",
		)
	resolved_root = root.resolve()
	path = (resolved_root / value).resolve()
	if resolved_root not in path.parents and path != resolved_root:
		raise QualityGateError(
			f"{field} must stay inside the repository.",
			check_id="python.contract",
			exit_code=2,
			recovery_action=f"correct {field} and run validate",
		)
	return path


def load_components(root: Path) -> list[PythonComponent]:
	try:
		manifest = load_manifest(root)
	except ValidationError as error:
		raise _manifest_error(error) from error
	components: list[PythonComponent] = []
	for index, item in enumerate(manifest.python, start=1):
		path = relative_path(root, item.path, f"python entry {index}.path")
		test_paths = tuple(
			relative_path(root, test_path, f"python entry {index}.test_paths[{test_index}]")
			for test_index, test_path in enumerate(item.test_paths)
		)
		missing_tests = [test_path for test_path in test_paths if not test_path.exists()]
		existing_tests = tuple(test_path for test_path in test_paths if test_path.exists())
		components.append(
			PythonComponent(
				path=path,
				tests=test_paths[0] if test_paths else None,
				requirements=None,
				typecheck=item.typecheck,
				dependency_inputs=tuple(
					relative_path(
						root,
						dependency_input,
						f"python entry {index}.dependency_inputs[{dependency_index}]",
					)
					for dependency_index, dependency_input in enumerate(item.dependency_inputs)
				),
				test_paths=existing_tests,
				timeout_seconds=item.timeout_seconds,
				missing_test_paths=tuple(missing_tests),
				path_exists=path.is_dir(),
			)
		)
	return components


_LOGGER = logging.getLogger(__name__)
MANIFEST_NAME = "quality-gate.toml"
POLICY_DIR = Path(__file__).resolve().parents[1] / "policy"
EXIT_UNCHECKED = 2
MAX_COMMAND_OUTPUT_CHARS = 16_384
MAX_COMMAND_OUTPUT_BYTES = MAX_COMMAND_OUTPUT_CHARS * 4 + 1
RUFF_THREADS_ENV = "QUALITY_GATE_RUFF_THREADS"
DEFAULT_RUFF_THREADS = 4
MAX_RUFF_THREADS = 64
MAX_DEPTRY_REPORT_BYTES = 1024 * 1024
MAX_DEPTRY_SOURCE_BYTES = 8 * 1024 * 1024
MAX_DEPTRY_TEXT_CHARS = 1000
PROCESS_CLEANUP_TIMEOUT_SECONDS = 1.0
CHECK_ID_COMPONENT_PARTS = 3
BIOME_POLICY = "biome.toml"
BIOME_CONFIG = "biome.json"
BIOME_MAX_FILE_BYTES = 5 * 1024 * 1024
_DEPTRY_MODULE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,199}$")
_DEPTRY_INLINE_IGNORE = re.compile(r"#\s*deptry:\s*ignore(?:\s*\[[A-Z0-9,\s]+\])?(?=\s|$)")
_DEPTRY_SUPPRESSION_KEYS = {
	"exclude",
	"extend_exclude",
	"ignore",
	"ignore_notebooks",
	"per_rule_ignores",
}


class OutputReadError(RuntimeError):
	"""A subprocess output reader could not finish safely."""


class QualityGateError(RuntimeError):
	"""A configuration or quality check prevents completion."""

	exit_code = 1

	def __init__(
		self,
		message: str,
		*,
		check_id: str = "runtime.command",
		exit_code: int = 1,
		recovery_action: str = "restore verification and retry the quality gate",
	) -> None:
		super().__init__(redact(message))
		self.check_id = check_id
		self.exit_code = exit_code
		self.recovery_action = recovery_action


_FIXED_CHECK_SCOPES = {
	"manifest.documents": "staged required documents",
	"secrets.candidate": "staged candidate tree",
	"secrets.history": "requested base-to-head Git range",
	"secrets.audit": "all reachable Git history",
}


class _OperationResults(list[CheckResult]):
	"""Retain each observed check immediately so a later timeout cannot erase it."""

	def __init__(self, root: Path) -> None:
		super().__init__()
		self.root = root
		self.manifest: Manifest | None = None

	def append(self, result: CheckResult) -> None:
		operation = current_operation()
		if operation is not None:
			operation.record_unmeasured_result(result, scope=self.scope_for(result.check_id))
		super().append(result)

	def extend(self, results: Iterable[CheckResult]) -> None:
		for result in results:
			self.append(result)

	def append_not_run(self, check_id: str, scope: str, reason: str) -> None:
		"""Retain an expected check that a completed prerequisite prevented."""
		operation = current_operation()
		if operation is not None:
			operation.note_not_run(check_id, scope, reason)
		self.append(
			CheckResult(
				check_id,
				Status.UNCHECKED,
				reason,
				recovery_action="complete the prerequisite and rerun the affected checks",
			)
		)

	def scope_for(self, check_id: str) -> str:
		manifest = self.manifest
		parts = check_id.split(".")
		python_index = _component_check_index(parts, "python")
		if (
			manifest is not None
			and python_index is not None
			and python_index < len(manifest.python)
		):
			return _python_component_check_scope(self.root, manifest.python[python_index], parts[2])
		web_index = _component_check_index(parts, "web")
		if manifest is not None and web_index is not None and web_index < len(manifest.web):
			return manifest.web[web_index].root
		if check_id in _FIXED_CHECK_SCOPES:
			return _FIXED_CHECK_SCOPES[check_id]
		if check_id.startswith("repository.git."):
			return "staged repository tree and Git index"
		if check_id.startswith("repository.documentation."):
			return "staged repository documentation"
		if check_id.startswith("web."):
			return "declared web component assets"
		if check_id.startswith("python."):
			return "declared Python components"
		if check_id.startswith("runtime."):
			return "selected policy and verification runtimes"
		return "staged candidate"


@dataclass(frozen=True)
class PythonComponent:
	path: Path
	tests: Path | None
	requirements: Path | None
	typecheck: bool
	test_paths: tuple[Path, ...] = ()
	timeout_seconds: int = 300
	missing_test_paths: tuple[Path, ...] = ()
	path_exists: bool = True
	dependency_inputs: tuple[Path, ...] = ()
	analysis_targets: tuple[str, ...] | None = None


@dataclass(frozen=True, slots=True)
class BiomeBinary:
	version: str
	path: str
	sha256: str


_PYTHON_MODULE_COMMAND_LENGTH = 3
