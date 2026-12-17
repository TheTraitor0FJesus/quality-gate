"""Isolate release verification and its native tool cache."""

from __future__ import annotations

import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType
from typing import cast


class ReleaseCacheError(RuntimeError):
	"""Release verification cannot use a cache safely outside its source repository."""


ComponentCommand = tuple[str, list[str], int]
ComponentCommands = Callable[..., list[ComponentCommand]]


def enable_mypy_traceback_diagnostics(runner: ModuleType) -> None:
	"""Capture Mypy tracebacks for safe release-audit frame extraction only."""
	if runner.__dict__.get("_release_mypy_tracebacks", False):
		return
	component_commands = cast(ComponentCommands, runner.__dict__["_component_commands"])

	def include_traceback(*args: object, **kwargs: object) -> list[ComponentCommand]:
		commands = component_commands(*args, **kwargs)
		return [
			(
				check_id,
				command
				if not check_id.endswith(".mypy") or "--show-traceback" in command
				else [*command, "--show-traceback"],
				timeout,
			)
			for check_id, command, timeout in commands
		]

	runner.__dict__["_component_commands"] = include_traceback
	runner.__dict__["_release_mypy_tracebacks"] = True


@contextmanager
def release_cache_environment(
	root: Path,
	environment: dict[str, str],
	*,
	cache_parent: Path | str | None = None,
) -> Iterator[tuple[Path, dict[str, str]]]:
	"""Share one external cache outside the source checkout."""
	from .process.temp_workspace import SYSTEM_TEMP_DIRECTORY

	parent = SYSTEM_TEMP_DIRECTORY if cache_parent is None else Path(cache_parent).expanduser()
	try:
		with tempfile.TemporaryDirectory(
			prefix="qg-",
			dir=parent,
		) as cache_root_text:
			cache_root = Path(cache_root_text).resolve()
			actual_root = root.resolve()
			if cache_root == actual_root or actual_root in cache_root.parents:
				raise ReleaseCacheError("release cache overlaps the source repository")
			audit_environment = environment.copy()
			audit_environment["XDG_CACHE_HOME"] = str(cache_root)
			audit_environment["QUALITY_GATE_ISOLATED_CHECKOUT"] = str(actual_root)
			yield cache_root, audit_environment
	except OSError as error:
		raise ReleaseCacheError("release cache is unavailable") from error


def audit_script(entry: str) -> str:
	"""Build the installed-artifact audit launcher with a non-retaining stdout marker."""
	if entry not in {"bootstrap_audit", "bootstrap_product_audit"}:
		raise ValueError("unsupported release audit entry point")
	return (
		"import sys\n"
		"from contextlib import redirect_stdout\n"
		"from pathlib import Path\n"
		"from quality_gate.release_diagnostics import (\n"
		"    audit_exception_frames, write_audit_diagnostic\n"
		")\n"
		"class _AuditOutputMarker:\n"
		"    rendered = False\n"
		"    def write(self, value):\n"
		"        self.rendered = self.rendered or bool(value)\n"
		"        return len(value)\n"
		"    def flush(self):\n"
		"        return None\n"
		"    def isatty(self):\n"
		"        return False\n"
		"audit_output = _AuditOutputMarker()\n"
		"diagnostic_path = Path(sys.argv[3])\n"
		"try:\n"
		"    from quality_gate.execution import runner_python_tools as gate_runner\n"
		"    from quality_gate.release_audit import enable_mypy_traceback_diagnostics\n"
		"    enable_mypy_traceback_diagnostics(gate_runner)\n"
		f"    from quality_gate.execution.runner import {entry}\n"
		"    with redirect_stdout(audit_output):\n"
		f"        verdict = {entry}(\n"
		"            Path(sys.argv[1]),\n"
		"            policy_release=sys.argv[2],\n"
		"        )\n"
		"except BaseException as error:\n"
		"    write_audit_diagnostic(\n"
		"        diagnostic_path,\n"
		"        exception_type=type(error).__name__,\n"
		"        exception_frames=audit_exception_frames(error),\n"
		"        report_rendered=audit_output.rendered,\n"
		"    )\n"
		"    raise\n"
		"write_audit_diagnostic(\n"
		"    diagnostic_path,\n"
		"    verdict=verdict,\n"
		"    report_rendered=audit_output.rendered,\n"
		")\n"
		"raise SystemExit(verdict.exit_code)\n"
	)


def runtime_tooling_script() -> str:
	"""Probe candidate coverage and pytest in each exact prepared interpreter."""
	return (
		"import subprocess, sys\n"
		"from pathlib import Path\n"
		"from quality_gate.environments.launcher import prepare_bootstrap\n"
		"environment = prepare_bootstrap(Path(sys.argv[1]), policy_release=sys.argv[2], "
		"cache_dir=Path(sys.argv[3]))\n"
		"versions = {tool.name: tool.version for tool in environment.release_manifest.tools}\n"
		"from quality_gate.environments.runtime import runtime_users\n"
		"with runtime_users(environment.runtimes):\n"
		"    for runtime in environment.runtimes:\n"
		"        if not runtime.intact() or runtime.python is None:\n"
		"            raise SystemExit('prepared component runtime is unavailable')\n"
		"        print(f'runtime tooling: {runtime.python}', flush=True)\n"
		"        for tool in ('coverage', 'pytest'):\n"
		"            command = [str(runtime.python), '-B', '-m', tool, '--version']\n"
		"            result = subprocess.run(command, capture_output=True, text=True, check=True)\n"
		"            print(f'{command}: exit={result.returncode} "
		"{result.stdout.strip()}', flush=True)\n"
		"            if versions[tool] not in result.stdout.split():\n"
		"                raise SystemExit(f'{tool} version differs from release inventory')\n"
	)
