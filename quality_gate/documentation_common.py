"""Bounded shared primitives for documentation checks."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from . import runner as _runner
from .documentation_links import _resolve_target
from .documentation_markdown import markdown_tokens
from .operation_support import run_check_process

MAX_DOCUMENTATION_FILES = 512
MAX_DOCUMENTATION_FINDINGS = 20
MAX_DOCUMENTATION_TOOL_BYTES = 1024 * 1024


def select_files(
	root: Path, patterns: tuple[str, ...]
) -> tuple[list[tuple[str, Path]], tuple[_runner.Finding, ...]]:
	selected: dict[str, Path] = {}
	try:
		for pattern in patterns:
			matched = False
			for path in root.glob(pattern):
				if path.is_symlink() or not path.is_file():
					continue
				selected[path.relative_to(root).as_posix()] = path
				matched = True
				if len(selected) > MAX_DOCUMENTATION_FILES:
					return [], (finding(pattern, "documentation selection exceeds its file limit"),)
			if not matched:
				return [], (finding(pattern, "required documentation selection is empty"),)
	except (OSError, ValueError):
		return [], (finding("documentation", "documentation selection could not be expanded"),)
	return sorted(selected.items()), ()


def json_command(
	root: Path,
	command: tuple[str, ...],
	timeout_seconds: int,
	message: str,
) -> tuple[Any | None, tuple[_runner.Finding, ...]]:
	with _runner.temporary_directory(root) as directory:
		try:
			result = run_check_process(
				list(command),
				cwd=root,
				environment=_runner._safe_environment(directory),
				timeout=timeout_seconds,
			)
		except (OSError, subprocess.TimeoutExpired):
			return None, (finding("documentation", message),)
	if result.returncode:
		return None, (finding("documentation", message),)
	if len(result.stdout) > MAX_DOCUMENTATION_TOOL_BYTES:
		return None, (
			finding("documentation", "documentation tooling output exceeds its byte limit"),
		)
	try:
		return json.loads(result.stdout.decode("utf-8")), ()
	except (UnicodeError, json.JSONDecodeError):
		return None, (
			finding("documentation", "documentation tooling returned invalid UTF-8 JSON"),
		)


def not_applicable(check_id: str, summary: str) -> _runner.CheckResult:
	return _runner.CheckResult(
		check_id,
		_runner.Status.NOT_APPLICABLE,
		summary,
		recovery_action="declare this documentation contract when it applies to the project",
	)


def unchecked(
	check_id: str, summary: str, findings: tuple[_runner.Finding, ...]
) -> _runner.CheckResult:
	return _runner.CheckResult(
		check_id,
		_runner.Status.UNCHECKED,
		summary,
		findings=findings[:MAX_DOCUMENTATION_FINDINGS],
		omitted_findings=max(0, len(findings) - MAX_DOCUMENTATION_FINDINGS),
		recovery_action="restore complete documentation inputs and retry the quality gate",
	)


def failed_or_passed(
	check_id: str, summary: str, findings: list[_runner.Finding]
) -> _runner.CheckResult:
	bounded = tuple(findings[:MAX_DOCUMENTATION_FINDINGS])
	return _runner.CheckResult(
		check_id,
		_runner.Status.FAILED if findings else _runner.Status.PASSED,
		summary,
		findings=bounded,
		omitted_findings=max(0, len(findings) - len(bounded)),
		recovery_action="repair the documented contract and retry the quality gate"
		if findings
		else None,
	)


def finding(path: str, message: str, line: int | None = None) -> _runner.Finding:
	return _runner.Finding(
		path=path, line=line, message=message, action="repair the documented contract"
	)


def anchors_for(path: Path) -> set[str]:
	from .documentation_links import _anchors

	try:
		return _anchors(path.read_text(encoding="utf-8"))
	except (OSError, UnicodeError):
		return set()


def links(text: str) -> list[tuple[int, str]]:
	from .documentation_links import _links

	return _links(text)


def resolve_document_target(root: Path, source: str, target: str) -> tuple[str, str] | None:
	parts = urlsplit(target)
	if parts.scheme or parts.netloc or target.startswith(("/", "//")):
		return None
	path = (root / Path(source).parent / unquote(parts.path)).resolve(strict=False)
	if not path.is_relative_to(root.resolve()):
		return None
	if not parts.path:
		path = root / source
	else:
		candidate = _resolve_target(path)
		if candidate is None:
			return None
		path = candidate
	return path.relative_to(root.resolve()).as_posix(), unquote(parts.fragment)


def lines_outside_fences(text: str) -> list[tuple[int, str]]:
	code_lines = {
		number + 1
		for token in markdown_tokens(text)
		if token.type in {"fence", "code_block"} and token.map
		for number in range(*token.map)
	}
	return [
		(number, line)
		for number, line in enumerate(text.splitlines(), 1)
		if number not in code_lines
	]
