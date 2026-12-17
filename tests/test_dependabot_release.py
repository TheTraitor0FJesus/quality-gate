from __future__ import annotations

import ast
from pathlib import Path

from quality_gate.checks.integrity_workflow_parser import _parse_workflow
from quality_gate.core.workflow_yaml import workflow_document


def test_release_body_edit_job_is_absent() -> None:
	root = Path(__file__).resolve().parents[1]
	assert not (root / ".github/workflows/dependabot-release-decision.yml").exists()
	assert not (root / "scripts/dependabot_release.py").exists()


def test_dependabot_jobs_skip_non_bot_pull_requests() -> None:
	filename = "dependabot-auto-merge.yml"
	root = Path(__file__).resolve().parents[1]
	relative = f".github/workflows/{filename}"
	workflow = _parse_workflow(root / relative, relative)
	jobs = workflow_document(workflow.source)["jobs"]
	conditions = [job.get("if") for job in jobs.values()]
	valid_context = {
		"user_login": "dependabot[bot]",
		"user_type": "Bot",
		"head_repo": "owner/quality-gate",
		"base_repo": "owner/quality-gate",
		"repository": "owner/quality-gate",
	}

	assert workflow.events == {"pull_request_target"}
	assert workflow.jobs
	assert len(conditions) == len(workflow.jobs)
	assert all(isinstance(condition, str) for condition in conditions)
	for condition in conditions:
		assert _evaluate_actions_condition(condition, valid_context)
		for field, value in (
			("user_login", "octocat"),
			("user_type", "User"),
			("user_login", "another[bot]"),
		):
			assert not _evaluate_actions_condition(condition, valid_context | {field: value})
		if filename == "dependabot-auto-merge.yml":
			for field in ("head_repo", "base_repo"):
				assert not _evaluate_actions_condition(
					condition, valid_context | {field: "attacker/fork"}
				)


def _evaluate_actions_condition(expression: str, context: dict[str, str]) -> bool:
	"""Evaluate this controller's equality and logical condition subset without eval()."""
	references = {
		"github.event.pull_request.user.login": "user_login",
		"github.event.pull_request.user.type": "user_type",
		"github.event.pull_request.head.repo.full_name": "head_repo",
		"github.event.pull_request.base.repo.full_name": "base_repo",
		"github.repository": "repository",
	}
	for reference, name in references.items():
		expression = expression.replace(reference, name)
	expression = expression.replace("&&", " and ").replace("||", " or ")
	root = ast.parse(expression, mode="eval")
	return bool(_evaluate_actions_node(root, context))


def _evaluate_actions_node(node: ast.AST, context: dict[str, str]) -> object:
	if isinstance(node, ast.Expression):
		return _evaluate_actions_node(node.body, context)
	if isinstance(node, ast.BoolOp):
		values = [_evaluate_actions_node(value, context) for value in node.values]
		if isinstance(node.op, ast.And):
			return all(values)
		if isinstance(node.op, ast.Or):
			return any(values)
	if isinstance(node, ast.Compare) and len(node.ops) == 1:
		if isinstance(node.ops[0], ast.Eq):
			return _evaluate_actions_node(node.left, context) == _evaluate_actions_node(
				node.comparators[0], context
			)
	if isinstance(node, ast.Name) and node.id in context:
		return context[node.id]
	if isinstance(node, ast.Constant):
		return node.value
	raise AssertionError(f"unsupported Actions expression node: {type(node).__name__}")
