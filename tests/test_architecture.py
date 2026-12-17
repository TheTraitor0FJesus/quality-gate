"""Enforce the provider package graph without importing the engine."""

import ast
import graphlib
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "quality_gate"
ALLOWED = {
	"core": set(),
	"process": {"core"},
	"environments": {"core", "process"},
	"publishing": {"core", "process"},
	"checks": {"core", "process", "environments", "publishing"},
	"editing": {"core", "process", "environments", "checks"},
	"ci": {"core", "process", "environments", "checks"},
	"execution": {"core", "process", "environments", "checks", "editing", "ci"},
}
ENTRYPOINTS = {
	"__main__",
	"__init__",
	"_host",
	"cli",
	"edit_cli",
	"install",
	"install_engine",
	"install_release",
	"install_diagnostics",
	"hooks",
	"hook_setup",
	"pytest_ci",
	"pytest_junit",
	"ci_candidate",
	"ci_parents",
	"ci_check",
	"release",
	"release_audit",
	"release_diagnostics",
	"release_static_diagnostics",
	"consumer_rollout",
	"release_rollout",
	"release_rollout_merge",
	"release_rollout_provider",
	"product_verification",
	"publication_cli",
	"runtime_cli",
}


def import_targets(tree: ast.AST, package: str) -> set[str]:
	names: set[str] = set()
	for node in ast.walk(tree):
		if isinstance(node, ast.Import):
			names.update(item.name for item in node.names)
		elif isinstance(node, ast.ImportFrom):
			module = importlib.util.resolve_name("." * node.level + (node.module or ""), package)
			names.update(
				f"{module}.{item.name}"
				for item in node.names
				if module != "quality_gate" or item.name != "__version__"
			)
		elif isinstance(node, ast.Constant) and isinstance(node.value, str):
			if "from quality_gate" in node.value or "import quality_gate" in node.value:
				names.update(import_targets(ast.parse(node.value), package))
	return names


def dynamic_target(call: ast.Call, package: str) -> str:
	keywords = {item.arg: item.value for item in call.keywords}
	target = call.args[0] if call.args else keywords["name"]
	assert isinstance(target, ast.Constant) and isinstance(target.value, str), ast.unparse(call)
	if not target.value.startswith("."):
		return target.value
	base = call.args[1] if len(call.args) > 1 else keywords.get("package")
	if isinstance(base, ast.Name) and base.id == "__package__":
		return importlib.util.resolve_name(target.value, package)
	assert isinstance(base, ast.Constant) and isinstance(base.value, str), ast.unparse(call)
	return importlib.util.resolve_name(target.value, base.value)


def imports(source: str, package: str) -> set[str]:
	tree = ast.parse(source)
	names = import_targets(tree, package)
	loaders = {"import_module", "__import__"}
	loaders.update(
		item.asname
		for item in ast.walk(tree)
		if isinstance(item, ast.alias) and item.name in loaders and item.asname
	)
	for node in ast.walk(tree):
		if not isinstance(node, ast.Call) or ast.unparse(node.func).split(".")[-1] not in loaders:
			continue
		names.add(dynamic_target(node, package))
	assert "quality_gate" not in names, "Import a capability directly, not the public facade"
	return {name.split(".")[1] for name in names if name.startswith("quality_gate.")}


@pytest.mark.parametrize(
	"source",
	[
		"import quality_gate.execution.runner",
		"worker = 'from quality_gate.execution import runner'",
		"worker = 'from quality_gate import execution'",
		"importlib.import_module('.execution.runner', 'quality_gate')",
		"importlib.import_module(name='.execution.runner', package='quality_gate')",
		"import importlib as lib; lib.import_module('..execution.runner', __package__)",
		"from ..execution import runner as exported",
		"from quality_gate import execution",
		"from importlib import import_module as load; load('quality_gate.execution.runner')",
		"__import__('quality_gate.execution')",
	],
)
def test_core_rejects_execution_dependency(source: str) -> None:
	assert imports(source, "quality_gate.core") - ALLOWED["core"] == {"execution"}


def test_package_dependencies() -> None:
	assert {path.stem for path in ROOT.glob("*.py")} == ENTRYPOINTS
	graph: dict[str, set[str]] = {name: set() for name in ALLOWED}
	for path in ROOT.rglob("*.py"):
		relative = path.relative_to(ROOT)
		if len(relative.parts) == 1:
			continue
		owner = relative.parts[0]
		package = ".".join(("quality_gate", *relative.parts[:-1]))
		dependencies = imports(path.read_text(encoding="utf-8"), package) - {owner}
		assert dependencies <= ALLOWED[owner], (relative, dependencies - ALLOWED[owner])
		graph[owner].update(dependencies)
	assert all((ROOT / name / "__init__.py").is_file() for name in graph)
	graphlib.TopologicalSorter(graph).prepare()
