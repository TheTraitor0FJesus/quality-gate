"""Every Python input has one analysis owner or a visible exclusion."""

import errno
import time
from pathlib import Path

import pytest
from test_typing_optout import manifest_text

from quality_gate.contract_models import Manifest
from quality_gate.contracts import ValidationError, parse_manifest
from quality_gate.edit_protocol import EditError
from quality_gate.edit_scope_inputs import managed_inventory
from quality_gate.python_scope import resolve_scope
from quality_gate.runner import _OperationResults
from quality_gate.runner_python_scope import python_scope

EDIT_SOURCE_LIMIT = 1024
LARGE_SOURCE_BYTES = 16 * 1024 * 1024 + 1
ERROR_PRIVILEGE_NOT_HELD = 1314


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


def _staged_scope_manifest(root: Path) -> Manifest:
	(root / "quality-gate.toml").write_text(
		"""[quality]
schema = 2
policy_release = "v5.1.0"

[repository]
name = "scope-fixture"
domains = ["repository", "python"]
required_documents = ["quality-gate.toml"]

[[python]]
name = "app"
path = "app"
python_version = "3.12"
dependency_inputs = []
test_paths = []
tests_applicable = false
tests_reason = "Ownership inventory fixture."
""",
		encoding="utf-8",
	)
	return parse_manifest((root / "quality-gate.toml").read_text(encoding="utf-8"))


def test_staged_scope_accepts_safe_non_python_file_symlink(tmp_path: Path) -> None:
	app = tmp_path / "app"
	app.mkdir()
	(app / "main.py").write_text("VALUE = 1\n", encoding="utf-8")
	docs = tmp_path / "docs"
	docs.mkdir()
	(docs / "guide.md").write_text("Guide\n", encoding="utf-8")
	try:
		(docs / "current.md").symlink_to("guide.md")
	except OSError as error:
		if (
			error.errno in {errno.EPERM, errno.EACCES}
			or getattr(error, "winerror", None) == ERROR_PRIVILEGE_NOT_HELD
		):
			pytest.skip("the host does not grant permission to create symbolic links")
		raise

	results = _OperationResults(tmp_path)
	scope = python_scope(tmp_path, _staged_scope_manifest(tmp_path), results)

	assert scope is not None
	assert scope.targets(0) == ("app/main.py",)
	assert results[-1].status.value == "passed"


def test_staged_scope_exceeds_edit_source_count_without_losing_ownership(tmp_path: Path) -> None:
	app = tmp_path / "app"
	app.mkdir()
	for index in range(EDIT_SOURCE_LIMIT + 1):
		(app / f"module_{index:04}.py").write_text("VALUE = 1\n", encoding="utf-8")

	results = _OperationResults(tmp_path)
	scope = python_scope(tmp_path, _staged_scope_manifest(tmp_path), results)

	assert scope is not None
	assert len(scope.targets(0)) == EDIT_SOURCE_LIMIT + 1
	assert results[-1].status.value == "passed"


def test_staged_scope_does_not_read_large_python_content(tmp_path: Path) -> None:
	app = tmp_path / "app"
	app.mkdir()
	large = app / "large.py"
	with large.open("wb") as source:
		source.seek(LARGE_SOURCE_BYTES - 1)
		source.write(b"\0")

	results = _OperationResults(tmp_path)
	scope = python_scope(tmp_path, _staged_scope_manifest(tmp_path), results)

	assert scope is not None
	assert scope.targets(0) == ("app/large.py",)
	assert results[-1].status.value == "passed"


@pytest.mark.parametrize("kind", ["python", "directory", "dangling", "outside"])
def test_staged_scope_does_not_hide_python_behind_links(tmp_path: Path, kind: str) -> None:
	root = tmp_path / "repository"
	root.mkdir()
	(root / "app").mkdir()
	(root / "app/main.py").write_text("VALUE = 1\n", encoding="utf-8")
	(tmp_path / "outside.md").write_text("outside\n", encoding="utf-8")
	manifest = _staged_scope_manifest(root)
	targets = {
		"python": "app/main.py",
		"directory": "app",
		"dangling": "missing",
		"outside": "../outside.md",
	}
	link = root / ("alias.py" if kind == "python" else "alias.md")
	try:
		link.symlink_to(targets[kind], target_is_directory=kind == "directory")
	except OSError as error:
		if (
			error.errno in {errno.EPERM, errno.EACCES}
			or getattr(error, "winerror", None) == ERROR_PRIVILEGE_NOT_HELD
		):
			pytest.skip("the host does not grant permission to create symbolic links")
		raise
	results = _OperationResults(root)
	assert python_scope(root, manifest, results) is None
	assert results[-1].status.value == "unchecked"
