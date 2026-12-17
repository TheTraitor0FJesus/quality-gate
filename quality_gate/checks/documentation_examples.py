"""Static checking of fenced documentation examples."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from ..core.contract_models import (
	DocumentationContract,
	DocumentationExamples,
	DocumentationLanguage,
)
from ..core.contracts import CheckResult, Finding
from ..environments.probe_environment import _safe_environment, temporary_directory
from ..process.operation_support import run_check_process
from .documentation_common import (
	failed_or_passed,
	finding,
	not_applicable,
	select_files,
	unchecked,
)
from .documentation_markdown import markdown_tokens

_REGION_START = re.compile(
	r"^\s*(?:#|//|/\*|<!--)\s*quality-gate-region:\s*([\w.-]+)\s*(?:-->)?\s*$"
)
_REGION_END = re.compile(
	r"^\s*(?:#|//|/\*|<!--)\s*quality-gate-region-end:\s*([\w.-]+)\s*(?:-->)?\s*$"
)


def documentation_examples_result(
	root: Path, contract: DocumentationContract | None, timeout_seconds: int
) -> CheckResult:
	check_id = "repository.documentation.examples"
	if contract is None:
		return not_applicable(check_id, "no structured documentation scope is declared")
	if contract.examples is None:
		if not contract.surfaces:
			return not_applicable(check_id, "no programming example scope is declared")
		return unchecked(
			check_id,
			"documentation example verification is not configured",
			(finding("documentation", "declare scoped paths, non-code fences, and static tools"),),
		)
	patterns = contract.examples.paths or tuple(
		pattern
		for surface in contract.surfaces
		for pattern in (*surface.learn, *surface.guides, *surface.quick_starts, *surface.reference)
	)
	paths, issue = select_files(root, patterns)
	if not paths and not issue:
		issue = (finding("documentation.examples.paths", "declared example selection is empty"),)
	if issue:
		return unchecked(check_id, "documentation example scope is incomplete", issue)
	language_by_fence = {
		fence: language for language in contract.examples.languages for fence in language.fences
	}
	return _check_examples(root, paths, contract.examples, language_by_fence, timeout_seconds)


def _check_block(
	root: Path,
	relative: str,
	line: int,
	fence_info: str,
	body: str,
	language: DocumentationLanguage,
	timeout: int,
) -> tuple[Finding | None, bool]:
	include = next(
		(
			part.removeprefix("include=")
			for part in fence_info.split()[1:]
			if part.startswith("include=")
		),
		None,
	)
	if include:
		if body.strip():
			return finding(
				relative, "include cannot replace a nonempty documented code block", line
			), False
		path_part, separator, region = include.partition("#")
		if not separator or not region:
			return finding(relative, "include syntax must use path#region", line), True
		target = (root / path_part).resolve(strict=False)
		if not target.is_relative_to(root.resolve()) or target.is_symlink() or not target.is_file():
			return finding(
				relative, "included source is missing or outside the candidate", line
			), True
		try:
			source = _extract_region(target.read_text(encoding="utf-8"), region)
		except (OSError, UnicodeError, ValueError):
			return finding(
				relative, "included source region is unreadable or ambiguous", line
			), True
	else:
		source = body
	with temporary_directory(root) as directory:
		file_path = Path(directory) / f"example.{language.name}"
		file_path.write_text(source, encoding="utf-8")
		command = [
			argument.replace("{file}", str(file_path)).replace("{root}", str(root))
			for argument in language.command
		]
		try:
			result = run_check_process(
				command,
				cwd=root,
				environment=_safe_environment(directory),
				timeout=timeout,
			)
		except (OSError, subprocess.TimeoutExpired):
			return finding(
				relative, "static checker could not complete within its declared limit", line
			), True
	if result.returncode:
		return finding(
			relative, f"static checker rejected the {language.name} example", line
		), False
	return None, False


def _extract_region(text: str, name: str) -> str:
	lines = text.splitlines(keepends=True)
	starts = [
		index
		for index, line in enumerate(lines)
		if (match := _REGION_START.match(line)) and match.group(1) == name
	]
	ends = [
		index
		for index, line in enumerate(lines)
		if (match := _REGION_END.match(line)) and match.group(1) == name
	]
	if len(starts) != 1 or len(ends) != 1 or starts[0] >= ends[0]:
		raise ValueError("source region is not unique")
	return "".join(lines[starts[0] + 1 : ends[0]])


def _code_blocks(text: str) -> list[tuple[int, str, str]]:
	return [
		((token.map[0] + 1) if token.map else 1, token.info.strip(), token.content)
		for token in markdown_tokens(text)
		if token.type in {"fence", "code_block"}
	]


def _check_examples(
	root: Path,
	paths: list[tuple[str, Path]],
	examples: DocumentationExamples,
	language_by_fence: dict[str, DocumentationLanguage],
	timeout_seconds: int,
) -> CheckResult:
	check_id = "repository.documentation.examples"
	findings: list[Finding] = []
	blocks = 0
	for relative, path in paths:
		try:
			text = path.read_text(encoding="utf-8")
		except (OSError, UnicodeError):
			return unchecked(
				check_id,
				"documentation example source is unreadable",
				(finding(relative, "document cannot be read as UTF-8"),),
			)
		for start_line, fence_info, body in _code_blocks(text):
			blocks += 1
			parts = fence_info.split()
			if not parts:
				return unchecked(
					check_id,
					"a code fence has no explicit language or classification",
					(
						finding(
							relative,
							"classify this fenced block or select a static checker",
							start_line,
						),
					),
				)
			fence_name = parts[0].casefold()
			if fence_name in examples.excluded_fences:
				continue
			language = language_by_fence.get(fence_name)
			if language is None:
				return unchecked(
					check_id,
					"a documentation language has no configured static checker",
					(
						finding(
							relative,
							f"unsupported or unclassified code fence: {fence_name}",
							start_line,
						),
					),
				)
			failure, unavailable = _check_block(
				root,
				relative,
				start_line,
				fence_info,
				body,
				language,
				min(timeout_seconds, language.timeout_seconds),
			)
			if unavailable:
				failure = failure or finding(relative, "static checker is unavailable", start_line)
				return unchecked(check_id, "static example verification is unavailable", (failure,))
			if failure is not None:
				findings.append(failure)
	if not blocks:
		return not_applicable(check_id, "declared documentation scope contains no fenced examples")
	return failed_or_passed(
		check_id, "documentation examples pass configured static checks", findings
	)
