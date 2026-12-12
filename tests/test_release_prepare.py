"""Local preparation edits only validated working-tree version metadata."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from quality_gate.cli import main

_INVALID = 2
pytest_plugins = ("test_edit_check", "release_prepare_fixture")


def _installed_prepare(
	root: Path, increment: str, installed_cli: tuple[Path, dict[str, str]]
) -> subprocess.CompletedProcess[str]:
	script, environment = installed_cli
	git_before = {
		p.relative_to(root): p.read_bytes() for p in (root / ".git").rglob("*") if p.is_file()
	}
	notes = (root / ".release/notes.md").read_bytes()
	result = subprocess.run(
		[str(script), "--root", str(root), "release", "prepare", increment],
		cwd=root.parent,
		env=environment,
		capture_output=True,
		text=True,
		encoding="utf-8",
		timeout=60,
		check=False,
	)
	assert result.returncode == 0, result.stdout + result.stderr
	assert {
		p.relative_to(root): p.read_bytes() for p in (root / ".git").rglob("*") if p.is_file()
	} == git_before
	assert (root / ".release/notes.md").read_bytes() == notes
	return result


def _git(root: Path, *args: str) -> str:
	return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def _run(monkeypatch: pytest.MonkeyPatch, root: Path, *args: str) -> int:
	monkeypatch.setattr(
		sys, "argv", ["quality-gate", "--root", str(root), "release", "prepare", *args]
	)
	return main()


@pytest.mark.parametrize(
	("kind", "version"), [("patch", "5.2.1"), ("minor", "5.3.0"), ("major", "6.0.0")]
)
def test_prepare_updates_all_projections_preserving_unrelated_bytes_and_index(
	consumer: Path,
	monkeypatch: pytest.MonkeyPatch,
	capsys: pytest.CaptureFixture[str],
	kind: str,
	version: str,
) -> None:
	before = {
		p.relative_to(consumer): p.read_bytes()
		for p in consumer.rglob("*")
		if p.is_file() and ".git" not in p.parts
	}
	index = _git(consumer, "write-tree")
	assert _run(monkeypatch, consumer, kind) == 0
	for relative in [".release/version.toml", "pyproject.toml", "package.json", "version.py"]:
		original = before[Path(relative)]
		assert (consumer / relative).read_bytes() == original.replace(b"5.2.0", version.encode(), 1)
	assert (consumer / ".release/notes.md").read_bytes() == before[Path(".release/notes.md")]
	assert _git(consumer, "write-tree") == index
	assert f"5.2.0 -> {version}" in capsys.readouterr().out
	assert _run(monkeypatch, consumer, kind) == _INVALID
	assert _run(monkeypatch, consumer, "--undo") == 0
	assert (consumer / ".release/version.toml").read_bytes() == before[
		Path(".release/version.toml")
	]


def test_inconsistent_projection_rejects_the_complete_plan(
	consumer: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	(consumer / "package.json").write_text('{"version": "v5.1.0"}', encoding="utf-8")
	before = (consumer / ".release/version.toml").read_bytes()
	assert _run(monkeypatch, consumer, "patch") == _INVALID
	assert (consumer / ".release/version.toml").read_bytes() == before


@pytest.mark.parametrize(
	"path,content",
	[
		("package.json", '{"version": "v5.2.0", "version": "v5.2.0"}'),
		("pyproject.toml", '[project]\nversion = "5.2.0"\nversion = "5.2.0"'),
		("version.py", '__version__ = "5.2.0"\n__version__ = compute_version()'),
	],
)
def test_ambiguous_projections_leave_all_version_files_unchanged(
	consumer: Path, monkeypatch: pytest.MonkeyPatch, path: str, content: str
) -> None:
	(consumer / path).write_text(content, encoding="utf-8")
	before = (consumer / ".release/version.toml").read_bytes()
	assert _run(monkeypatch, consumer, "patch") == _INVALID
	assert (consumer / ".release/version.toml").read_bytes() == before


def test_release_notes_cannot_be_a_version_edit_target(
	consumer: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
	config = consumer / ".release/publisher.toml"
	config.write_text(
		config.read_text(encoding="utf-8").replace(
			'path = "version.py"', 'path = ".release/notes.md"'
		),
		encoding="utf-8",
	)
	(consumer / ".release/notes.md").write_text('__version__ = "5.2.0"', encoding="utf-8")
	assert _run(monkeypatch, consumer, "patch") == _INVALID
	assert "protected preparation path" in capsys.readouterr().out
	assert (consumer / ".release/notes.md").read_text(encoding="utf-8") == '__version__ = "5.2.0"'


def test_alias_projection_paths_reject_the_complete_plan(
	consumer: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
	config = consumer / ".release/publisher.toml"
	config.write_text(
		config.read_text(encoding="utf-8")
		+ """
[[projections]]
path = "Package.json"
format = "json"
key = "version"
prefix = "v"
""",
		encoding="utf-8",
	)
	(consumer / "Package.json").write_bytes((consumer / "package.json").read_bytes())
	before = (consumer / ".release/version.toml").read_bytes()
	assert _run(monkeypatch, consumer, "patch") == _INVALID
	assert "ambiguous preparation paths" in capsys.readouterr().out
	assert (consumer / ".release/version.toml").read_bytes() == before


@pytest.mark.parametrize(
	"literal,kind",
	[
		('MAP = {\n    "v5.2.0": "5.2.0"\n}\n', "version-map"),
		('MAP = frozenset({\n    "v5.2.0"\n})\n', "candidate-policy"),
	],
)
def test_registration_without_a_separating_comma_cannot_write_an_invalid_candidate(
	consumer: Path,
	monkeypatch: pytest.MonkeyPatch,
	capsys: pytest.CaptureFixture[str],
	literal: str,
	kind: str,
) -> None:
	(consumer / "registrations.py").write_text(literal, encoding="utf-8")
	(consumer / ".release/preparation.toml").write_text(
		f'schema = 1\n[[registrations]]\npath = "registrations.py"\nkey = "MAP"\nkind = "{kind}"\n',
		encoding="utf-8",
	)
	before = (consumer / ".release/version.toml").read_bytes()
	assert _run(monkeypatch, consumer, "patch") == _INVALID
	assert "registration" in capsys.readouterr().out
	assert (consumer / ".release/version.toml").read_bytes() == before
	assert (consumer / "registrations.py").read_text(encoding="utf-8") == literal


@pytest.mark.parametrize("interruption", [OSError, KeyboardInterrupt])
def test_partial_write_has_explicit_resume_and_undo(
	consumer: Path, monkeypatch: pytest.MonkeyPatch, interruption: type[BaseException]
) -> None:
	from quality_gate import release_prepare

	replace = release_prepare._replace

	def fail(
		path: Path, content: bytes, mode: int, expected: tuple[bytes, os.stat_result] | None = None
	) -> None:
		if path.name == "package.json":
			raise interruption("injected write interruption")
		replace(path, content, mode, expected)

	with monkeypatch.context() as context:
		context.setattr(release_prepare, "_replace", fail)
		if interruption is KeyboardInterrupt:
			with pytest.raises(KeyboardInterrupt):
				_run(monkeypatch, consumer, "patch")
		else:
			assert _run(monkeypatch, consumer, "patch") == _INVALID
	assert (consumer / "temp/release-prepare.json").exists()
	assert _run(monkeypatch, consumer, "--resume") == 0
	assert json.loads((consumer / "package.json").read_bytes())["version"] == "v5.2.1"
	assert _run(monkeypatch, consumer, "--undo") == 0
	assert json.loads((consumer / "package.json").read_bytes())["version"] == "v5.2.0"


def test_recovery_preserves_concurrent_user_edits(
	consumer: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	assert _run(monkeypatch, consumer, "patch") == 0
	path = consumer / "pyproject.toml"
	content = path.read_bytes() + b"# user edit after preparation\n"
	path.write_bytes(content)
	assert _run(monkeypatch, consumer, "--undo") == _INVALID
	assert path.read_bytes() == content
	assert (
		(consumer / ".release/version.toml")
		.read_bytes()
		.startswith(b'# authority\r\nversion = "5.2.1"')
	)


def test_concurrent_edit_after_planning_prevents_all_version_writes(
	consumer: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	from quality_gate import release_prepare

	write = release_prepare.write_at

	def edit_after_plan(path: Path, parent: int | None, content: bytes, mode: int) -> None:
		write(path, parent, content, mode)
		(consumer / "package.json").write_bytes(b'{"version":"v5.2.0","user":"concurrent"}')

	monkeypatch.setattr(release_prepare, "write_at", edit_after_plan)
	before = (consumer / ".release/version.toml").read_bytes()
	assert _run(monkeypatch, consumer, "patch") == _INVALID
	assert (consumer / ".release/version.toml").read_bytes() == before
	assert json.loads((consumer / "package.json").read_bytes())["user"] == "concurrent"


def test_a_symlink_projection_cannot_escape_the_repository(
	consumer: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	outside = consumer.parent / "outside.json"
	outside.write_bytes((consumer / "package.json").read_bytes())
	(consumer / "package.json").unlink()
	try:
		(consumer / "package.json").symlink_to(outside)
	except OSError:
		pytest.skip("file symlinks require platform support")
	before = (consumer / ".release/version.toml").read_bytes()
	assert _run(monkeypatch, consumer, "patch") == _INVALID
	assert (consumer / ".release/version.toml").read_bytes() == before
	assert b"v5.2.0" in outside.read_bytes()


@pytest.mark.skipif(os.name != "nt", reason="Windows junction validation")
def test_a_reparse_directory_cannot_redirect_preparation(
	consumer: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
	outside = consumer.parent / "foreign-release"
	shutil.copytree(consumer / ".release", outside)
	(consumer / ".release").rename(consumer / ".release-original")
	result = subprocess.run(
		["cmd", "/c", "mklink", "/J", str(consumer / ".release"), str(outside)],
		capture_output=True,
		check=False,
	)
	assert result.returncode == 0, result.stdout + result.stderr
	before = (outside / "version.toml").read_bytes()
	assert _run(monkeypatch, consumer, "patch") == _INVALID
	assert "unsafe symlink/reparse preparation path" in capsys.readouterr().out
	assert (outside / "version.toml").read_bytes() == before


@pytest.mark.parametrize("operation", ["patch", "--resume", "--undo"])
def test_ancestor_replacement_at_the_write_cannot_modify_foreign_files(
	consumer: Path,
	monkeypatch: pytest.MonkeyPatch,
	capsys: pytest.CaptureFixture[str],
	operation: str,
) -> None:
	import base64

	directory = consumer / ".release"
	if operation != "patch":
		assert _run(monkeypatch, consumer, "patch") == 0
		if operation == "--resume":
			plan = json.loads((consumer / "temp/release-prepare.json").read_bytes())
			(directory / "version.toml").write_bytes(base64.b64decode(plan["files"][0]["before"]))
	outside = consumer.parent / "foreign"
	outside.mkdir()
	foreign = outside / "version.toml"
	foreign.write_bytes(b"foreign data must survive\n")
	replace = os.replace
	blocked = False
	attempted = False
	foreign_stage: Path | None = None

	def swap_ancestor(source: str, target: str | Path, **kwargs: int | None) -> None:
		nonlocal attempted, blocked, foreign_stage
		if Path(source).name == "version.toml" and not attempted:
			attempted = True
			try:
				directory.rename(consumer / ".release-held")
			except PermissionError:
				blocked = True
			else:
				if os.name == "nt":
					result = subprocess.run(
						["cmd", "/c", "mklink", "/J", str(directory), str(outside)],
						capture_output=True,
						check=False,
					)
					assert result.returncode == 0, result.stdout + result.stderr
				else:
					directory.symlink_to(outside, target_is_directory=True)
				foreign_stage = outside / Path(target).name
				foreign_stage.write_bytes(b"another foreign file\n")
		replace(source, target, **kwargs)

	monkeypatch.setattr(os, "replace", swap_ancestor)
	code = _run(monkeypatch, consumer, operation)
	assert attempted
	if blocked:
		assert code == 0
	else:
		assert code == _INVALID
		assert "unsafe symlink/reparse preparation path" in capsys.readouterr().out
	assert foreign.read_bytes() == b"foreign data must survive\n"
	if foreign_stage is not None:
		assert foreign_stage.read_bytes() == b"another foreign file\n"


@pytest.mark.parametrize("operation", ["patch", "--resume", "--undo"])
@pytest.mark.parametrize("race", ["target", "state"])
def test_concurrent_replacement_at_effect_preserves_foreign_data(
	consumer: Path, monkeypatch: pytest.MonkeyPatch, operation: str, race: str
) -> None:
	from quality_gate import release_prepare

	version = consumer / ".release/version.toml"
	state = consumer / "temp"
	_start_operation(consumer, monkeypatch, operation, version)
	replace = release_prepare._replace
	attempted = False
	blocked = False
	names = ["release-prepare.json", "release-prepare.lock"]

	def intervene(
		path: Path, content: bytes, mode: int, expected: tuple[bytes, os.stat_result] | None = None
	) -> None:
		nonlocal attempted, blocked
		if path == version:
			attempted = True
			if race == "target":
				other = consumer / "user-edit"
				other.write_bytes(b"concurrent edit")
				os.replace(other, version)
			else:
				try:
					state.rename(consumer / "held-state")
				except PermissionError:
					blocked = True
				else:
					state.mkdir()
					for name in names:
						(state / name).write_bytes(b"foreign")
		replace(path, content, mode, expected)

	monkeypatch.setattr(release_prepare, "_replace", intervene)
	code = _run(monkeypatch, consumer, operation)
	assert attempted
	if race == "target":
		assert version.read_bytes() == b"concurrent edit"
		assert code == _INVALID
	elif blocked:
		assert code == 0
	else:
		assert code == _INVALID
		assert (consumer / "held-state/release-prepare.json").is_file()
		for name in names:
			assert (state / name).read_bytes() == b"foreign"


def test_tampered_recovery_plan_does_not_apply_arbitrary_content(
	consumer: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	import base64

	assert _run(monkeypatch, consumer, "patch") == 0
	journal = consumer / "temp/release-prepare.json"
	plan = json.loads(journal.read_bytes())
	plan["files"][0]["after"] = base64.b64encode(b"changed without a valid edit plan").decode()
	journal.write_text(json.dumps(plan), encoding="utf-8")
	before = (consumer / ".release/version.toml").read_bytes()
	assert _run(monkeypatch, consumer, "--resume") == _INVALID
	assert (consumer / ".release/version.toml").read_bytes() == before


@pytest.mark.parametrize(
	"increment,version", [("patch", "5.2.1"), ("minor", "5.3.0"), ("major", "6.0.0")]
)
def test_installed_provider_preparation_registers_the_candidate_and_retains_historical_policies(
	consumer: Path, installed_cli: tuple[Path, dict[str, str]], increment: str, version: str
) -> None:
	import ast
	import tomllib

	provider = Path(__file__).resolve().parents[1]
	paths = [
		".release/publisher.toml",
		".release/preparation.toml",
		"quality_gate/release_contract.py",
		"quality_gate/edit_protocol.py",
		"tests/edit_check_support78.py",
		"pyproject.toml",
		"quality_gate/__init__.py",
		"templates/quality-gate.toml",
		"quality-gate.toml",
	]
	for relative in paths:
		target = consumer / relative
		target.parent.mkdir(parents=True, exist_ok=True)
		shutil.copyfile(provider / relative, target)
	policy = (consumer / "quality-gate.toml").read_bytes()
	assert f"5.2.0 -> {version}" in _installed_prepare(consumer, increment, installed_cli).stdout
	assert (consumer / "quality-gate.toml").read_bytes() == policy
	assert (
		tomllib.loads((consumer / "templates/quality-gate.toml").read_text(encoding="utf-8"))[
			"quality"
		]["policy_release"]
		== "v" + version
	)
	contract = ast.parse((consumer / "quality_gate/release_contract.py").read_bytes())
	values = {
		n.targets[0].id: ast.literal_eval(n.value)
		for n in contract.body
		if isinstance(n, ast.Assign)
		and isinstance(n.targets[0], ast.Name)
		and n.targets[0].id
		in {
			"UNIFIED_RELEASE",
			"UNIFIED_RELEASE_PACKAGE_VERSION",
			"UNIFIED_RELEASE_PACKAGE_VERSIONS",
		}
	}
	assert values["UNIFIED_RELEASE"] == "v" + version
	assert values["UNIFIED_RELEASE_PACKAGE_VERSION"] == version
	assert values["UNIFIED_RELEASE_PACKAGE_VERSIONS"]["v" + version] == version
	for relative, name, required in [
		("quality_gate/edit_protocol.py", "SUPPORTED_POLICIES", "v" + version),
		("tests/edit_check_support78.py", "RELEASED_EDIT_POLICIES", "v5.2.0"),
	]:
		tree = ast.parse((consumer / relative).read_bytes())
		node = next(
			n.value
			for n in tree.body
			if isinstance(n, ast.Assign)
			and isinstance(n.targets[0], ast.Name)
			and n.targets[0].id == name
		)
		assert isinstance(node, ast.Call)
		assert required in ast.literal_eval(node.args[0])


@pytest.mark.parametrize(
	"increment,version", [("patch", "5.2.1"), ("minor", "5.3.0"), ("major", "6.0.0")]
)
def test_installed_consumer_preparation_satisfies_normal_metadata_validation(
	consumer: Path, installed_cli: tuple[Path, dict[str, str]], increment: str, version: str
) -> None:
	import tomllib

	from quality_gate.publication import prepare_version
	from quality_gate.publication_config import validate_config
	from quality_gate.publication_flow_support import _authority, _projection

	before = {
		path: (consumer / path).read_bytes()
		for path in [".release/version.toml", "pyproject.toml", "package.json", "version.py"]
	}
	assert f"5.2.0 -> {version}" in _installed_prepare(consumer, increment, installed_cli).stdout
	config = tomllib.loads((consumer / ".release/publisher.toml").read_text(encoding="utf-8"))
	validate_config(config)
	projections = [
		_projection((consumer / item["path"]).read_text(encoding="utf-8"), item)
		for item in config["projections"]
	]
	assert prepare_version(
		version=_authority((consumer / ".release/version.toml").read_text(encoding="utf-8")),
		base_version="5.2.0",
		baseline="5.2.0",
		projections=projections,
	) == {"status": "validated", "version": version, "release": True}
	for path, content in before.items():
		assert (consumer / path).read_bytes() == content.replace(b"5.2.0", version.encode(), 1)


def _start_operation(
	consumer: Path, monkeypatch: pytest.MonkeyPatch, operation: str, version: Path
) -> None:
	original = version.read_bytes()
	if operation != "patch":
		assert _run(monkeypatch, consumer, "patch") == 0
		if operation == "--resume":
			version.write_bytes(original)
