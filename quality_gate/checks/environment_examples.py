"""Check dotenv examples against bounded static Python environment reads."""

from __future__ import annotations

import tokenize
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path

from ..core.contract_models import CheckResult, EnvironmentExample, Finding, Manifest, Status
from ..core.contract_supplemental import (
	MAX_ENVIRONMENT_EXAMPLE_BYTES,
	MAX_ENVIRONMENT_EXAMPLE_TOTAL_BYTES,
	MAX_ENVIRONMENT_SOURCE_FILE_BYTES,
	MAX_ENVIRONMENT_SOURCE_TOTAL_BYTES,
)
from ..core.contracts import MAX_FINDINGS_PER_CHECK
from ..core.environment_example_inputs import ExampleIssue, parse_example_keys
from .environment_example_readers import (
	ReaderAnalysis,
	ReaderIssue,
	inspect_environment_reads,
)


def _read_bounded(path: Path, limit: int) -> bytes:
	with path.open("rb") as stream:
		contents = stream.read(limit + 1)
	if len(contents) > limit:
		raise ValueError("input exceeds the configured byte limit")
	return contents


def _source_text(contents: bytes) -> str:
	encoding, _ = tokenize.detect_encoding(BytesIO(contents).readline)
	return contents.decode(encoding)


def _finding_for_example_issue(
	declaration: EnvironmentExample, issue: ExampleIssue
) -> tuple[str, Finding]:
	if issue.kind == "duplicate_assignment" and issue.key is not None:
		target = (
			f"{declaration.name}::{declaration.example}::{issue.line}::"
			f"duplicate_assignment::{issue.key}"
		)
		message = f"duplicate environment assignment for {issue.key}"
	else:
		target = f"{declaration.name}::{declaration.example}::{issue.line}::malformed_assignment"
		message = "malformed environment assignment"
	return target, Finding(
		path=declaration.example,
		line=issue.line,
		message=message,
		action="correct the assignment in the environment example",
	)


def _finding_for_reader_issue(source: str, issue: ReaderIssue) -> Finding:
	return Finding(
		path=source,
		line=issue.line,
		message=f"environment access is not statically complete ({issue.kind})",
		action="review this environment access and use a supported literal form where possible",
	)


@dataclass(slots=True)
class _ResultState:
	check_id: str
	manifest: Manifest
	findings: list[Finding] = field(default_factory=list)
	waived_findings: list[Finding] = field(default_factory=list)
	waived_targets: list[str] = field(default_factory=list)
	failure_count: int = 0
	incomplete_count: int = 0
	waived_count: int = 0

	def _append_finding(self, finding: Finding) -> None:
		if len(self.findings) < MAX_FINDINGS_PER_CHECK:
			self.findings.append(finding)

	def record_incomplete(self, finding: Finding) -> None:
		self.incomplete_count += 1
		self._append_finding(finding)

	def record_candidate(self, target: str, finding: Finding) -> None:
		if self.manifest.resolve_waiver(self.check_id, target) is not None:
			self.waived_count += 1
			self.waived_targets.append(target)
			if len(self.waived_findings) < MAX_FINDINGS_PER_CHECK:
				self.waived_findings.append(finding)
			return
		self.failure_count += 1
		self._append_finding(finding)

	def record_example_issues(
		self, declaration: EnvironmentExample, example_issues: tuple[ExampleIssue, ...]
	) -> None:
		for example_issue in example_issues:
			target, finding = _finding_for_example_issue(declaration, example_issue)
			self.record_candidate(target, finding)

	def record_reader_issues(self, source: str, reader_issues: tuple[ReaderIssue, ...]) -> None:
		for reader_issue in reader_issues:
			self.record_incomplete(_finding_for_reader_issue(source, reader_issue))

	def unresolved_result(self) -> CheckResult:
		status = Status.UNCHECKED if self.incomplete_count else Status.FAILED
		summary = (
			"environment-example analysis has unresolved or failed findings"
			if self.incomplete_count
			else "environment examples do not cover the declared static reads"
		)
		return CheckResult(
			self.check_id,
			status,
			summary,
			findings=tuple(self.findings),
			recovery_action="complete static review and resolve every environment-example finding",
			omitted_findings=max(
				0,
				self.failure_count
				+ self.incomplete_count
				- min(len(self.findings), MAX_FINDINGS_PER_CHECK),
			),
		)

	def result(self) -> CheckResult:
		if self.incomplete_count or self.failure_count:
			return self.unresolved_result()
		if self.waived_count:
			return CheckResult(
				self.check_id,
				Status.WAIVED,
				"environment-example findings have exact current waivers",
				findings=tuple(self.waived_findings),
				waiver_target=self.waived_targets[0],
				omitted_findings=max(0, self.waived_count - len(self.waived_findings)),
			)
		return CheckResult(
			self.check_id,
			Status.PASSED,
			"environment examples cover all statically recognized environment reads",
		)


@dataclass(slots=True)
class _ReadBudgets:
	example_bytes: int = MAX_ENVIRONMENT_EXAMPLE_TOTAL_BYTES
	source_bytes: int = MAX_ENVIRONMENT_SOURCE_TOTAL_BYTES

	def read_example(self, path: Path) -> bytes:
		contents = _read_bounded(path, min(MAX_ENVIRONMENT_EXAMPLE_BYTES, self.example_bytes))
		self.example_bytes -= len(contents)
		return contents

	def read_source(self, path: Path) -> bytes:
		contents = _read_bounded(path, min(MAX_ENVIRONMENT_SOURCE_FILE_BYTES, self.source_bytes))
		self.source_bytes -= len(contents)
		return contents


def _read_example(
	root: Path,
	declaration: EnvironmentExample,
	budgets: _ReadBudgets,
	state: _ResultState,
) -> frozenset[str] | None:
	try:
		contents = budgets.read_example(root / declaration.example)
		example_keys, example_issues = parse_example_keys(contents.decode("utf-8-sig"))
	except (OSError, UnicodeError, ValueError):
		state.record_incomplete(
			Finding(
				path=declaration.example,
				message="environment example is unavailable or exceeds its input limit",
				action="restore a readable environment example within the configured size limit",
			)
		)
		return None
	state.record_example_issues(declaration, example_issues)
	return example_keys


def _read_source(
	root: Path,
	source: str,
	python_version: str,
	budgets: _ReadBudgets,
) -> ReaderAnalysis | None:
	try:
		source_bytes = budgets.read_source(root / source)
		return inspect_environment_reads(_source_text(source_bytes), source, python_version)
	except (OSError, UnicodeError, ValueError, SyntaxError, RecursionError, tokenize.TokenError):
		return None


def _record_missing_keys(
	declaration: EnvironmentExample,
	source: str,
	example_keys: frozenset[str],
	analysis: ReaderAnalysis,
	state: _ResultState,
) -> None:
	for read in analysis.reads:
		if read.key in example_keys:
			continue
		target = f"{declaration.name}::{source}::{read.line}::missing_key::{read.key}"
		finding = Finding(
			path=source,
			line=read.line,
			message=f"required environment key {read.key} is missing from {declaration.example}",
			action="add the key to the environment example or remove the environment read",
		)
		state.record_candidate(target, finding)


def _check_sources(
	root: Path,
	declaration: EnvironmentExample,
	python_version: str,
	example_keys: frozenset[str],
	budgets: _ReadBudgets,
	state: _ResultState,
) -> None:
	for source in declaration.selected_sources:
		analysis = _read_source(root, source, python_version, budgets)
		if analysis is None:
			state.record_incomplete(
				Finding(
					path=source,
					message="source could not be analyzed completely",
					action="restore a readable source file using the declared Python grammar",
				)
			)
			continue
		state.record_reader_issues(source, analysis.issues)
		_record_missing_keys(declaration, source, example_keys, analysis, state)


def environment_example_result(root: Path, manifest: Manifest, component_index: int) -> CheckResult:
	"""Compare one declared Python component with its environment examples."""
	component = manifest.python[component_index]
	check_id = f"python.component_{component_index + 1}.environment_examples"
	declarations = component.environment_examples
	if not declarations:
		return CheckResult(
			check_id,
			Status.NOT_APPLICABLE,
			"no environment example is declared for this Python component",
			recovery_action=(
				"declare an environment example if the component depends on environment keys"
			),
		)
	state = _ResultState(check_id, manifest)
	budgets = _ReadBudgets()
	for declaration in declarations:
		example_keys = _read_example(root, declaration, budgets, state)
		if example_keys is not None:
			_check_sources(
				root, declaration, component.python_version, example_keys, budgets, state
			)
	return state.result()
