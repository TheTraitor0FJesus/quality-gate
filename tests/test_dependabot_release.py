from __future__ import annotations

import ast
import copy
from collections.abc import Mapping
from pathlib import Path

import pytest

from quality_gate.integrity_workflow_parser import _parse_workflow
from quality_gate.integrity_workflows import _single_workflow_findings
from quality_gate.publication import PUBLICATION, PublicationError, parse_decision
from quality_gate.workflow_yaml import workflow_document
from scripts.dependabot_release import DECISION, update_decision


class FakePullAPI:
	def __init__(self, body: str | None = "Dependabot changelog") -> None:
		self.pull: dict[str, object] = {
			"number": 12,
			"state": "open",
			"user": {"login": "dependabot[bot]", "type": "Bot"},
			"head": {"sha": "a" * 40},
			"base": {"ref": "main"},
			"body": body,
		}
		self.patches = 0

	def get(self, path: str) -> object:
		assert path == "/pulls/12"
		return copy.deepcopy(self.pull)

	def patch(self, path: str, payload: Mapping[str, object]) -> dict[str, object]:
		assert path == "/pulls/12"
		self.patches += 1
		self.pull.update(payload)
		return copy.deepcopy(self.pull)


@pytest.mark.parametrize("body", [None, "", "Existing notes\n\n<details>details</details>"])
def test_dependabot_decision_preserves_body_and_is_idempotent(body: str | None) -> None:
	api = FakePullAPI(body)
	assert update_decision(api, 12)
	result = api.pull["body"]
	assert isinstance(result, str)
	assert result.startswith(body or "")
	assert result.endswith(DECISION)
	assert set(parse_decision(result)) == {"No release"}
	assert not update_decision(api, 12)
	assert api.patches == 1


@pytest.mark.parametrize(
	"body",
	[
		"## Release\n\n- No release: ранее\n\n## Release\n\n- No release: два\n",
		"## Release\n\n- Version: 1.0.0\n",
		"```\nunfinished fence",
	],
)
def test_ambiguous_body_is_not_overwritten(body: str) -> None:
	api = FakePullAPI(body)
	with pytest.raises(PublicationError):
		update_decision(api, 12)
	assert api.pull["body"] == body
	assert api.patches == 0


def test_existing_release_decision_is_not_overwritten() -> None:
	body = f"## Release\n- Version: 1.0.0\n- Changes: example\n- Publication: {PUBLICATION}\n"
	api = FakePullAPI(body)
	with pytest.raises(PublicationError, match="explicit release decision"):
		update_decision(api, 12)
	assert api.pull["body"] == body
	assert api.patches == 0


@pytest.mark.parametrize(
	"author", [{"login": "dependabot[bot]", "type": "User"}, {"login": "other", "type": "Bot"}]
)
def test_other_authors_cannot_receive_automatic_decision(author: dict[str, str]) -> None:
	api = FakePullAPI()
	api.pull["user"] = author
	with pytest.raises(PublicationError, match="not an open Dependabot"):
		update_decision(api, 12)
	assert api.patches == 0


def test_changed_body_is_not_overwritten() -> None:
	class ConcurrentEdit(FakePullAPI):
		def __init__(self) -> None:
			super().__init__()
			self.reads = 0

		def get(self, path: str) -> object:
			self.reads += 1
			if self.reads > 1:
				self.pull["body"] = "Owner edited the description"
			return super().get(path)

	api = ConcurrentEdit()
	with pytest.raises(PublicationError, match="changed while"):
		update_decision(api, 12)
	assert api.patches == 0


def test_app_workflow_accepts_only_exact_provider_template(tmp_path: Path) -> None:
	root = Path(__file__).resolve().parents[1]
	relative = ".github/workflows/dependabot-release-decision.yml"
	content = (root / relative).read_text(encoding="utf-8")
	path = tmp_path / "decision.yml"
	path.write_text(content, encoding="utf-8")
	workflow = _parse_workflow(path, relative)
	assert not _single_workflow_findings(workflow, True)
	assert _single_workflow_findings(workflow, False)
	path.write_text(
		content.replace("permission-pull-requests: write", "permission-contents: write"),
		encoding="utf-8",
	)
	assert _single_workflow_findings(_parse_workflow(path, relative), True)


@pytest.mark.parametrize(
	"filename",
	["dependabot-auto-merge.yml", "dependabot-release-decision.yml"],
)
def test_dependabot_jobs_skip_non_bot_pull_requests(filename: str) -> None:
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
