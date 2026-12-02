"""Every Python input has one analysis owner or a visible exclusion."""

import time
from pathlib import Path

import pytest
from test_typing_optout import manifest_text

from quality_gate.contracts import ValidationError, parse_manifest
from quality_gate.edit_protocol import EditError
from quality_gate.edit_scope_inputs import managed_inventory
from quality_gate.python_scope import resolve_scope


def test_external_tests_stubs_and_auxiliary_files_have_one_owner() -> None:
	manifest = parse_manifest(
		manifest_text("v5.0.1")
		.replace("test_paths = []", 'test_paths = ["tests"]')
		.replace("tests_applicable = false", "tests_applicable = true")
		.replace('tests_reason = "No tests for this disposable contract fixture."\n', "")
		+ 'analysis_paths = ["tools/**/*.py", "tests/**/*.py"]\n'
	)
	scope = resolve_scope(
		manifest, ("app/main.py", "tests/conftest.py", "tools/task.py", "app/api.pyi")
	)
	assert scope.targets(0) == ("app/api.pyi", "app/main.py", "tests/conftest.py", "tools/task.py")
	assert not scope.issues


def test_unowned_and_ambiguous_files_are_reported_separately() -> None:
	text = manifest_text("v5.0.1")
	component = text[text.index("[[python]]") :].replace('name = "app"', 'name = "other"')
	scope = resolve_scope(parse_manifest(text + component), ("app/api.py", "unknown.pyi"))
	assert [(item.path, item.kind) for item in scope.issues] == [
		("app/api.py", "ambiguous_owner"),
		("unknown.pyi", "missing_owner"),
	]


def test_reasoned_exclusions_precede_ownership_and_are_visible() -> None:
	text = (
		'[[python_scope_exclusions]]\nname = "generated"\npaths '
		'= ["app/generated.py"]\nreason = "Generated fixture"\n'
	) + manifest_text("v5.0.1")
	scope = resolve_scope(parse_manifest(text), ("app/main.py", "app/generated.py"))
	assert scope.targets(0) == ("app/main.py",)
	assert scope.excluded == (("app/generated.py", "generated"),)
	assert not scope.issues


@pytest.mark.parametrize("pattern", ["../bad.py", "/bad.py", "-bad.py", "a/**bad.py", "a/{b}.py"])
def test_unsafe_analysis_patterns_are_rejected(pattern: str) -> None:
	with pytest.raises(ValidationError):
		parse_manifest(manifest_text("v5.0.1") + f'analysis_paths = ["{pattern}"]\n')


def test_managed_inventory_rejects_empty_analysis_declaration(tmp_path: Path) -> None:
	manifest = parse_manifest(manifest_text("v5.0.1") + 'analysis_paths = ["tools/**/*.py"]\n')
	(tmp_path / "app").mkdir()
	(tmp_path / "app/main.py").write_text("VALUE = 1\n", encoding="utf-8")
	with pytest.raises(EditError, match="configuration"):
		managed_inventory(tmp_path, manifest, manifest.python[0], time.monotonic() + 3)


def test_managed_inventory_rejects_missing_declared_source_root(tmp_path: Path) -> None:
	manifest = parse_manifest(manifest_text("v5.0.1") + 'source_roots = ["shared"]\n')
	(tmp_path / "app").mkdir()
	(tmp_path / "app/main.py").write_text("VALUE = 1\n", encoding="utf-8")
	with pytest.raises(EditError, match="dependencies"):
		managed_inventory(tmp_path, manifest, manifest.python[0], time.monotonic() + 3)
