"""codex hook adapter codex_adapter_git."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TextIO

from .codex_adapter_scanners import git_env
from .codex_hook_adapter_common import (
	GATE_SUMMARY_DETAIL_LIMIT,
	MAX_TEST_DEPTH,
	MYPY_TIMEOUT_SECONDS,
	PYTEST_TIMEOUT_SECONDS,
	QUALITY_GATE_MANIFEST,
	RUFF_TIMEOUT_SECONDS,
	SKIP_DIRS,
	as_text,
)
from .native_quality_gate import run_released_quality_gate


def run_git(args: list[str], cwd: str, timeout: int = 5) -> tuple[int, str]:
	try:
		result = subprocess.run(
			["git", *args],
			cwd=cwd,
			capture_output=True,
			text=True,
			encoding="utf-8",
			errors="replace",
			timeout=timeout,
			env=git_env(),
		)
		return result.returncode, as_text(result.stdout).strip()
	except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
		return 1, ""


def current_git_branch(cwd: str) -> str | None:
	"""Return the checked-out branch, an empty detached state, or ``None`` on failure."""
	returncode, branch = run_git(["branch", "--show-current"], cwd)
	return branch if returncode == 0 else None


def repo_root() -> str:
	result = subprocess.run(
		["git", "rev-parse", "--show-toplevel"],
		capture_output=True,
		text=True,
		encoding="utf-8",
		errors="replace",
		timeout=10,
		env=git_env(),
	)
	return os.path.normpath(as_text(result.stdout).strip()) if result.returncode == 0 else ""


def venv_python(root: str) -> str | None:
	for candidate in (
		os.path.join(root, ".venv", "Scripts", "python.exe"),
		os.path.join(root, ".venv", "bin", "python"),
	):
		if os.path.isfile(candidate):
			return candidate
	return None


def staged_files(root: str) -> set[str]:
	result = subprocess.run(
		["git", "diff", "--cached", "--name-only", "--diff-filter=ACM"],
		cwd=root,
		capture_output=True,
		text=True,
		encoding="utf-8",
		errors="replace",
		timeout=10,
		env=git_env(),
	)
	if result.returncode != 0:
		return set()
	return {os.path.abspath(os.path.join(root, rel)) for rel in as_text(result.stdout).splitlines()}


def has_ruff_config(root: str) -> bool:
	for dirpath, dirnames, filenames in os.walk(root):
		dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
		if "ruff.toml" in filenames:
			return True
		if "pyproject.toml" in filenames:
			try:
				if "[tool.ruff]" in Path(dirpath, "pyproject.toml").read_text(
					encoding="utf-8", errors="replace"
				):
					return True
			except OSError:
				pass
	return False


def find_baseline_config(root: str) -> str | None:
	candidate = os.path.join(root, ".github", "ruff-baseline.toml")
	return candidate if os.path.isfile(candidate) else None


def find_project_ruff_dir(root: str) -> str | None:
	for dirpath, dirnames, filenames in os.walk(root):
		dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
		if "ruff.toml" in filenames:
			return dirpath
	return None


def filter_py_files_under(files: set[str], target_dir: str) -> list[str]:
	target_dir_abs = os.path.abspath(target_dir)
	result: list[str] = []
	for abs_path in files:
		if not abs_path.endswith(".py"):
			continue
		if not abs_path.startswith(target_dir_abs + os.sep) and abs_path != target_dir_abs:
			continue
		if os.path.isfile(abs_path):
			result.append(os.path.relpath(abs_path, target_dir_abs))
	return result


def run_ruff_commands(
	commands: tuple[list[str], ...], cwd: str, interpreter: str
) -> tuple[str, str]:
	for command in commands:
		try:
			result = subprocess.run(
				command,
				cwd=cwd,
				capture_output=True,
				text=True,
				encoding="utf-8",
				errors="replace",
				timeout=RUFF_TIMEOUT_SECONDS,
			)
		except FileNotFoundError:
			return (
				"block",
				f"ruff not found ({interpreter} -m ruff). Install it with: pip install ruff.",
			)
		except subprocess.TimeoutExpired:
			return "block", "ruff check timed out after 60s. Commit blocked."
		if result.returncode != 0:
			return "block", (as_text(result.stdout) + as_text(result.stderr)).strip()
	return "pass", ""


def run_ruff_gate(root: str, files: set[str]) -> tuple[str, str]:
	if not has_ruff_config(root):
		return "skip", ""
	interpreter = venv_python(root) or sys.executable
	baseline = find_baseline_config(root)
	if baseline is not None:
		commands = (
			[
				interpreter,
				"-m",
				"ruff",
				"check",
				"--output-format",
				"concise",
				"--config",
				baseline,
				".",
			],
			[
				interpreter,
				"-m",
				"ruff",
				"format",
				"--check",
				"--config",
				baseline,
				".",
			],
		)
		return run_ruff_commands(commands, root, interpreter)
	project_dir = find_project_ruff_dir(root)
	cwd = project_dir or root
	targets = filter_py_files_under(files, cwd)
	if not targets:
		return "skip", ""
	command = [interpreter, "-m", "ruff", "check", "--output-format", "concise", *targets]
	return run_ruff_commands((command,), cwd, interpreter)


def find_test_dir(root: str) -> str | None:
	for current_root, dirs, files in os.walk(root):
		rel = os.path.relpath(current_root, root)
		depth = 0 if rel == "." else rel.count(os.sep) + 1
		if os.path.basename(current_root) == "tests" and any(
			f.startswith("test_") and f.endswith(".py") for f in files
		):
			return current_root
		if depth >= MAX_TEST_DEPTH:
			dirs[:] = []
	return None


def run_pytest_gate(root: str, files: set[str]) -> tuple[str, str]:
	test_dir = find_test_dir(root)
	if not test_dir:
		return "skip", ""
	env = dict(os.environ)
	env["PYTHONIOENCODING"] = "utf-8"
	try:
		result = subprocess.run(
			[
				venv_python(root) or sys.executable,
				"-m",
				"pytest",
				test_dir,
				"-p",
				"no:cacheprovider",
				"--continue-on-collection-errors",
				"-q",
			],
			cwd=root,
			capture_output=True,
			text=True,
			encoding="utf-8",
			errors="replace",
			timeout=PYTEST_TIMEOUT_SECONDS,
			env=env,
		)
	except FileNotFoundError:
		return "skip", ""
	except subprocess.TimeoutExpired:
		return "block", "pytest timed out after 300s. Commit blocked."
	if result.returncode == 0:
		return "pass", ""
	if "No module named pytest" in as_text(result.stderr):
		return "skip", ""
	return "block", (as_text(result.stdout) + as_text(result.stderr)).strip()


def find_mypy_root(root: str) -> str | None:
	for dirpath, dirnames, filenames in os.walk(root):
		dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
		if "mypy.ini" in filenames:
			return dirpath
		if "pyproject.toml" in filenames:
			try:
				if "[tool.mypy]" in Path(dirpath, "pyproject.toml").read_text(
					encoding="utf-8", errors="replace"
				):
					return dirpath
			except OSError:
				pass
	return None


def run_mypy_gate(root: str, files: set[str]) -> tuple[str, str]:
	mypy_root = find_mypy_root(root)
	if not mypy_root:
		return "skip", ""
	targets = filter_py_files_under(files, mypy_root)
	if not targets:
		return "skip", ""
	interpreter = venv_python(root) or sys.executable
	try:
		result = subprocess.run(
			[interpreter, "-m", "mypy", *targets],
			cwd=mypy_root,
			capture_output=True,
			text=True,
			encoding="utf-8",
			errors="replace",
			timeout=MYPY_TIMEOUT_SECONDS,
		)
	except FileNotFoundError:
		return "skip", ""
	except subprocess.TimeoutExpired:
		return "block", "mypy timed out after 120s. Commit blocked."
	if result.returncode == 0:
		return "pass", ""
	return "block", (as_text(result.stdout) + as_text(result.stderr)).strip()


def run_gate_safely(
	name: str,
	fn: Callable[[str, set[str]], tuple[str, str]],
	root: str,
	files: set[str],
) -> tuple[str, str]:
	try:
		return fn(root, files)
	except Exception as exc:
		return "block", f"{name} gate crashed: {exc}"


def run_shared_quality_gate(root: str) -> tuple[str, str]:
	"""Run the immutable v2 release declared by the repository."""
	if not Path(root, QUALITY_GATE_MANIFEST).is_file():
		return "skip", ""
	try:
		result = run_released_quality_gate(Path(root), staged=True, capture_output=True)
	except (OSError, ValueError) as error:
		return "block", f"quality-gate is unchecked: {error}"
	if result.returncode == 0:
		return "pass", ""
	return "block", (as_text(result.stdout) + as_text(result.stderr)).strip()


def summarize_gate_detail(detail: str | None) -> str:
	"""Keep a failure reason useful when the command runner drops hook stderr."""
	normalized = " ".join(as_text(detail).split())
	if not normalized:
		return "The gate failed without diagnostic output."
	if len(normalized) <= GATE_SUMMARY_DETAIL_LIMIT:
		return normalized
	return f"{normalized[: GATE_SUMMARY_DETAIL_LIMIT - 3]}..."


def gate_recovery_action(name: str, detail: str | None) -> str:
	lower_detail = as_text(detail).lower()
	if name == "pytest" and (
		"temporary directory" in lower_detail or "permissionerror" in lower_detail
	):
		return "Set writable TMP and TEMP values for the global pre-commit hook, then retry."
	return "Fix the reported failure, then retry the commit."


def format_git_gate_summary(name: str, detail: str | None) -> str:
	"""Return the actionable failure report that command runners expose to agents."""
	return "\n".join(
		[
			f"COMMIT BLOCKED: {name.upper()}",
			"Cause:",
			summarize_gate_detail(detail),
			"Action:",
			gate_recovery_action(name, detail),
		]
	)


def emit_gate_report(message: str | None, *, stream: TextIO | None = None) -> None:
	"""Print a gate report without failing on a legacy Windows console encoding."""
	target = sys.stdout if stream is None else stream
	encoding = target.encoding or "utf-8"
	safe_message = as_text(message).encode(encoding, errors="backslashreplace").decode(encoding)
	print(safe_message, file=target)


def run_git_pre_commit() -> None:
	root = repo_root()
	if not root:
		sys.exit(0)
	files = staged_files(root)
	if not files:
		sys.exit(0)
	shared_status, shared_detail = run_shared_quality_gate(root)
	if shared_status == "pass":
		sys.exit(0)
	if shared_status == "block":
		report = format_git_gate_summary("quality-gate", shared_detail)
		emit_gate_report(report)
		emit_gate_report(
			f"QUALITY-GATE FAILED - COMMIT BLOCKED\n{shared_detail}", stream=sys.stderr
		)
		sys.exit(1)
	with ThreadPoolExecutor(max_workers=3) as executor:
		futures = {
			name: executor.submit(run_gate_safely, name, fn, root, files)
			for name, fn in GATES.items()
		}
		results = {name: future.result() for name, future in futures.items()}
	failed = [name for name, (status, _) in results.items() if status == "block"]
	if not failed:
		sys.exit(0)
	summaries = [format_git_gate_summary(name, results[name][1]) for name in failed]
	full_reports = [
		f"{name.upper()} FAILED - COMMIT BLOCKED\n{results[name][1]}" for name in failed
	]
	emit_gate_report("\n\n".join(summaries))
	emit_gate_report("\n\n".join(full_reports), stream=sys.stderr)
	emit_gate_report("Fix the findings before commit.", stream=sys.stderr)
	sys.exit(1)


GATES: dict[str, Callable[[str, set[str]], tuple[str, str]]] = {
	"ruff": run_ruff_gate,
	"pytest": run_pytest_gate,
	"mypy": run_mypy_gate,
}
