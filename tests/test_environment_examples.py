"""Environment-example contract and analysis behavior."""

from __future__ import annotations

import tomllib
from datetime import date, timedelta
from pathlib import Path
from shutil import copytree
from typing import IO

import pytest

from quality_gate.contract_models import Status
from quality_gate.contract_supplemental import ValidationError
from quality_gate.contracts import load_manifest
from quality_gate.environment_example_inputs import parse_example_keys
from quality_gate.environment_example_readers import inspect_environment_reads
from quality_gate.environment_examples import environment_example_result


def _environment_fixture(
	root: Path, *, source: str = 'import os\nTOKEN = os.getenv("TOKEN")\n'
) -> None:
	(root / "app").mkdir(parents=True)
	(root / "README.md").write_text("fixture\n", encoding="utf-8")
	(root / ".env.example").write_text("TOKEN=\n", encoding="utf-8")
	(root / "app/settings.py").write_text(source, encoding="utf-8")
	(root / "quality-gate.toml").write_text(
		"""waivers = []

[quality]
schema = 2
policy_release = "v5.0.1"

[repository]
name = "environment-fixture"
domains = ["repository", "python"]
required_documents = ["quality-gate.toml", "README.md"]

[[python]]
name = "app"
path = "app"
python_version = "3.12"
dependency_inputs = []
test_paths = []
tests_applicable = false
tests_reason = "fixture has no tests"
timeout_seconds = 300

[[python.environment_examples]]
name = "app-config"
example = ".env.example"
sources = ["app/**/*.py"]
""",
		encoding="utf-8",
	)


def test_manifest_loads_environment_example_declaration(tmp_path: Path) -> None:
	_environment_fixture(tmp_path)

	manifest = load_manifest(tmp_path)

	declaration = manifest.python[0].environment_examples[0]
	assert declaration.name == "app-config"
	assert declaration.example == ".env.example"
	assert declaration.sources == ("app/**/*.py",)
	assert declaration.selected_sources == ("app/settings.py",)


def test_dotenv_parser_keeps_only_keys_and_accepts_blank_and_quoted_values() -> None:
	keys, issues = parse_example_keys(
		"# comment\nTOKEN=\nexport SECRET=\"private value\" # note\nEMPTY=''\n"
	)

	assert keys == {"TOKEN", "SECRET", "EMPTY"}
	assert issues == ()
	assert "private value" not in repr((keys, issues))


def test_dotenv_parser_reports_duplicate_and_malformed_assignments_without_values() -> None:
	keys, issues = parse_example_keys('TOKEN=first\nTOKEN="second"\nBROKEN="private')

	assert keys == {"TOKEN"}
	assert [(issue.line, issue.kind, issue.key) for issue in issues] == [
		(2, "duplicate_assignment", "TOKEN"),
		(3, "malformed_assignment", "BROKEN"),
	]
	assert "first" not in repr((keys, issues))
	assert "second" not in repr((keys, issues))
	assert "private" not in repr((keys, issues))


def test_reader_recognizes_supported_import_aliases_in_nested_branches() -> None:
	analysis = inspect_environment_reads(
		"""import os as system
from os import getenv as read_env, environ as environment

def read():
	if False:
		system.getenv("FIRST")
		read_env(key="SECOND")
		environment["THIRD"]
		environment.get("FOURTH")
""",
		"app/settings.py",
		"3.12",
	)

	assert {read.key for read in analysis.reads} == {"FIRST", "SECOND", "THIRD", "FOURTH"}
	assert analysis.issues == ()


def test_reader_recognizes_unambiguous_assignment_aliases() -> None:
	analysis = inspect_environment_reads(
		"""import os
from os import environ
read_env = os.getenv
environment = os.environ
imported_environment = environ
first = read_env("FIRST")
second = environment["SECOND"]
third = imported_environment["THIRD"]
""",
		"app/settings.py",
		"3.12",
	)

	assert {read.key for read in analysis.reads} == {"FIRST", "SECOND", "THIRD"}
	assert analysis.issues == ()


@pytest.mark.parametrize("prefix", [".", ".."])
@pytest.mark.parametrize("reader", ["getenv", "environ"])
def test_reader_does_not_classify_relative_os_imports(prefix: str, reader: str) -> None:
	call = 'read("TOKEN")' if reader == "getenv" else 'read["TOKEN"]'
	analysis = inspect_environment_reads(
		f"from {prefix}os import {reader} as read\nVALUE = {call}\n",
		"app/settings.py",
		"3.12",
	)

	assert analysis.reads == ()
	assert analysis.issues == ()


def test_template_keeps_analysis_paths_on_python_component() -> None:
	template = (Path(__file__).resolve().parents[1] / "templates/quality-gate.toml").read_text(
		encoding="utf-8"
	)
	python_section = template.split("# [[python]]", 1)[1].split("# Add one [[web]]", 1)[0]
	template = "# [[python]]" + python_section
	selected = (
		"[[python]]",
		"[[python.environment_examples]]",
		"analysis_paths =",
		"name =",
		"example =",
		"sources =",
	)
	example = "\n".join(
		line.removeprefix("# ")
		for line in template.splitlines()
		if line.startswith("# ") and line.removeprefix("# ").startswith(selected)
	)
	component = tomllib.loads(example)["python"][0]

	assert component["analysis_paths"] == ["tools/**/*.py", "migrations/**/*.py", "stubs/**/*.pyi"]
	assert "analysis_paths" not in component["environment_examples"][0]


def test_reader_ignores_environment_writes_and_shadowed_parameters() -> None:
	analysis = inspect_environment_reads(
		"""import os
os.environ["WRITE"] = "value"
os.environ.update({"UPDATE": "value"})
os.environ["READ_MODIFY_WRITE"] += "value"

def local(os):
	os.getenv("SHADOWED")

os.environ.get("READ")
""",
		"app/settings.py",
		"3.12",
	)

	assert [(read.key, read.line) for read in analysis.reads] == [
		("READ_MODIFY_WRITE", 4),
		("READ", 9),
	]
	assert analysis.issues == ()


@pytest.mark.parametrize(
	("source", "kind"),
	[
		("import os\nos.getenv(key_name)\n", "computed_key"),
		('if enabled:\n\timport os\nos.getenv("TOKEN")\n', "unresolved_binding"),
		('from settings import *\ngetenv("TOKEN")\n', "unresolved_binding"),
		('import os\nfrom settings import *\nos.getenv("TOKEN")\n', "unresolved_binding"),
		('import os\nos = custom\nos.getenv("TOKEN")\n', "unresolved_binding"),
	],
)
def test_reader_marks_computed_and_ambiguous_access_unchecked(source: str, kind: str) -> None:
	analysis = inspect_environment_reads(source, "app/settings.py", "3.12")

	assert analysis.reads == ()
	assert [issue.kind for issue in analysis.issues] == [kind]


def test_manifest_rejects_unknown_fields_and_empty_source_scopes(tmp_path: Path) -> None:
	_environment_fixture(tmp_path)
	manifest_path = tmp_path / "quality-gate.toml"
	manifest_path.write_text(
		manifest_path.read_text(encoding="utf-8").replace(
			'name = "app-config"', 'name = "app-config"\nunknown = true'
		),
		encoding="utf-8",
	)

	with pytest.raises(ValidationError, match="unknown field"):
		load_manifest(tmp_path)

	manifest_path.write_text(
		manifest_path.read_text(encoding="utf-8")
		.replace('sources = ["app/**/*.py"]', "sources = []")
		.replace("unknown = true\n", ""),
		encoding="utf-8",
	)
	with pytest.raises(ValidationError, match="at least one target"):
		load_manifest(tmp_path)

	manifest_path.write_text(
		manifest_path.read_text(encoding="utf-8").replace(
			"sources = []", 'sources = ["../outside.py"]'
		),
		encoding="utf-8",
	)
	with pytest.raises(ValidationError, match="repository-relative"):
		load_manifest(tmp_path)


def test_manifest_rejects_a_source_owned_by_multiple_components(tmp_path: Path) -> None:
	_environment_fixture(tmp_path)
	manifest_path = tmp_path / "quality-gate.toml"
	manifest_path.write_text(
		manifest_path.read_text(encoding="utf-8")
		+ """
[[python]]
name = "overlapping-component"
path = "app"
python_version = "3.12"
dependency_inputs = []
test_paths = []
tests_applicable = false
tests_reason = "fixture has no tests"
timeout_seconds = 300
""",
		encoding="utf-8",
	)

	with pytest.raises(ValidationError, match="exactly one production component"):
		load_manifest(tmp_path)


def test_manifest_rejects_mapping_one_source_to_multiple_examples(tmp_path: Path) -> None:
	_environment_fixture(tmp_path)
	manifest_path = tmp_path / "quality-gate.toml"
	manifest_path.write_text(
		manifest_path.read_text(encoding="utf-8")
		+ """
[[python.environment_examples]]
name = "second-example"
example = ".env.other.example"
sources = ["app/settings.py"]
""",
		encoding="utf-8",
	)

	with pytest.raises(ValidationError, match="multiple environment examples"):
		load_manifest(tmp_path)


def test_missing_environment_key_fails_and_exact_waiver_does_not_hide_another_key(
	tmp_path: Path,
) -> None:
	_environment_fixture(
		tmp_path, source='import os\nFIRST = os.getenv("FIRST")\nSECOND = os.getenv("SECOND")\n'
	)
	manifest = load_manifest(tmp_path)
	result = environment_example_result(tmp_path, manifest, 0)

	assert result.status is Status.FAILED
	assert [finding.message for finding in result.findings] == [
		"required environment key FIRST is missing from .env.example",
		"required environment key SECOND is missing from .env.example",
	]

	waiver_target = "app-config::app/settings.py::2::missing_key::FIRST"
	_add_waiver(tmp_path, waiver_target)
	waived_manifest = load_manifest(tmp_path)
	waived_result = environment_example_result(tmp_path, waived_manifest, 0)

	assert waived_result.status is Status.FAILED
	assert [finding.message for finding in waived_result.findings] == [
		"required environment key SECOND is missing from .env.example"
	]
	assert waiver_target not in repr(waived_result.findings)


def test_comprehension_target_does_not_hide_module_environment_read(tmp_path: Path) -> None:
	_environment_fixture(
		tmp_path,
		source=(
			"import os\ndef read(values):\n\t[os for os in values]\n\treturn os.getenv('TOKEN')\n"
		),
	)
	(tmp_path / ".env.example").write_text("", encoding="utf-8")
	manifest = load_manifest(tmp_path)

	missing = environment_example_result(tmp_path, manifest, 0)

	assert missing.status is Status.FAILED
	assert [finding.message for finding in missing.findings] == [
		"required environment key TOKEN is missing from .env.example"
	]

	(tmp_path / ".env.example").write_text("TOKEN=\n", encoding="utf-8")
	repaired = environment_example_result(tmp_path, manifest, 0)
	assert repaired.status is Status.PASSED


@pytest.mark.parametrize(
	"expression",
	[
		"[os for os in values]",
		"{os for os in values}",
		"{os: os for os in values}",
		"(os for os in values)",
	],
)
def test_comprehension_targets_are_local_and_outer_iterable_is_analyzed(
	tmp_path: Path, expression: str
) -> None:
	comprehension = expression.replace("values", 'os.getenv("TOKEN")')
	_environment_fixture(
		tmp_path,
		source=(f"import os\ndef read(values):\n\t{comprehension}\n\treturn os.getenv('TOKEN')\n"),
	)
	analysis = inspect_environment_reads(
		(tmp_path / "app/settings.py").read_text(encoding="utf-8"), "app/settings.py", "3.12"
	)

	assert [read.key for read in analysis.reads] == ["TOKEN", "TOKEN"]
	assert analysis.issues == ()


def test_comprehension_walrus_binding_uses_enclosing_scope() -> None:
	analysis = inspect_environment_reads(
		"import os\n[(environment := os.environ) for item in values]\nenvironment['TOKEN']\n",
		"app/settings.py",
		"3.12",
	)

	assert [read.key for read in analysis.reads] == ["TOKEN"]
	assert analysis.issues == ()


def test_class_comprehension_target_does_not_hide_class_environment_read(
	tmp_path: Path,
) -> None:
	_environment_fixture(
		tmp_path,
		source=(
			"class Settings:\n"
			"\timport os\n"
			"\tvalues = [os for os in ()]\n"
			"\tTOKEN = os.getenv('TOKEN')\n"
		),
	)
	(tmp_path / ".env.example").write_text("", encoding="utf-8")
	result = environment_example_result(tmp_path, load_manifest(tmp_path), 0)

	assert result.status is Status.FAILED
	assert [finding.message for finding in result.findings] == [
		"required environment key TOKEN is missing from .env.example"
	]


def test_exact_waiver_waives_only_when_all_conclusive_findings_match(tmp_path: Path) -> None:
	_environment_fixture(tmp_path, source='import os\nVALUE = os.getenv("TOKEN")\n')
	(tmp_path / ".env.example").write_text("", encoding="utf-8")
	waiver_target = "app-config::app/settings.py::2::missing_key::TOKEN"
	_add_waiver(tmp_path, waiver_target)

	result = environment_example_result(tmp_path, load_manifest(tmp_path), 0)

	assert result.status is Status.WAIVED
	assert result.waiver_target == waiver_target


def test_environment_values_are_not_returned_in_diagnostics(tmp_path: Path) -> None:
	_environment_fixture(tmp_path, source='import os\nVALUE = os.getenv("TOKEN")\n')
	(tmp_path / ".env.example").write_text(
		"TOKEN=secret-sentinel\nTOKEN=other-secret\n", encoding="utf-8"
	)

	result = environment_example_result(tmp_path, load_manifest(tmp_path), 0)

	assert result.status is Status.FAILED
	assert "secret-sentinel" not in repr(result)
	assert "other-secret" not in repr(result)
	assert any("duplicate" in finding.message for finding in result.findings)


def test_invalid_python_grammar_is_unchecked(tmp_path: Path) -> None:
	_environment_fixture(tmp_path, source='import os\nVALUE = os.getenv("TOKEN"\n')

	result = environment_example_result(tmp_path, load_manifest(tmp_path), 0)

	assert result.status is Status.UNCHECKED
	assert result.findings[0].message == "source could not be analyzed completely"


def test_dotenv_and_python_source_are_never_executed(tmp_path: Path) -> None:
	sentinel = tmp_path / "must-not-be-created"
	_environment_fixture(
		tmp_path,
		source=(
			'import os\nVALUE = os.getenv("TOKEN")\n'
			f'from pathlib import Path\nPath({str(sentinel)!r}).write_text("executed")\n'
		),
	)
	(tmp_path / ".env.example").write_text("TOKEN=$(touch must-not-be-created)\n", encoding="utf-8")

	result = environment_example_result(tmp_path, load_manifest(tmp_path), 0)

	assert result.status is Status.PASSED
	assert not sentinel.exists()


def test_oversized_example_and_source_are_unchecked(tmp_path: Path) -> None:
	_environment_fixture(tmp_path)
	manifest = load_manifest(tmp_path)
	(tmp_path / ".env.example").write_text("X" * (256 * 1024 + 1), encoding="utf-8")

	oversized_example = environment_example_result(tmp_path, manifest, 0)
	assert oversized_example.status is Status.UNCHECKED
	assert "X" * 100 not in repr(oversized_example)

	(tmp_path / ".env.example").write_text("TOKEN=\n", encoding="utf-8")
	(tmp_path / "app/settings.py").write_text("#" + "x" * (512 * 1024 + 1), encoding="utf-8")
	oversized_source = environment_example_result(tmp_path, manifest, 0)
	assert oversized_source.status is Status.UNCHECKED
	assert "x" * 100 not in repr(oversized_source)


def test_undeclared_environment_example_is_not_applicable(tmp_path: Path) -> None:
	_environment_fixture(tmp_path)
	manifest_path = tmp_path / "quality-gate.toml"
	manifest_path.write_text(
		manifest_path.read_text(encoding="utf-8").split("\n[[python.environment_examples]]", 1)[0],
		encoding="utf-8",
	)

	result = environment_example_result(tmp_path, load_manifest(tmp_path), 0)

	assert result.status is Status.NOT_APPLICABLE


def test_environment_example_scan_opens_each_input_once_for_many_keys(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	read_count = 1000
	source = "import os\n" + "".join(
		f'VALUE_{index} = os.getenv("KEY_{index}")\n' for index in range(read_count)
	)
	_environment_fixture(tmp_path, source=source)
	example = "".join(f"KEY_{index}=\n" for index in range(read_count))
	(tmp_path / ".env.example").write_text(example, encoding="utf-8")
	manifest = load_manifest(tmp_path)
	source_path = (tmp_path / "app/settings.py").resolve()
	example_path = (tmp_path / ".env.example").resolve()
	open_counts = {source_path: 0, example_path: 0}
	original_open = Path.open

	def tracked_open(
		path: Path,
		mode: str = "r",
		buffering: int = -1,
		encoding: str | None = None,
		errors: str | None = None,
		newline: str | None = None,
	) -> IO[str] | IO[bytes]:
		resolved = path.resolve()
		if resolved in open_counts:
			open_counts[resolved] += 1
		return original_open(path, mode, buffering, encoding, errors, newline)

	monkeypatch.setattr(Path, "open", tracked_open)
	result = environment_example_result(tmp_path, manifest, 0)

	assert result.status is Status.PASSED
	assert open_counts == {source_path: 1, example_path: 1}


def test_snapshot_environment_check_reads_candidate_snapshot_not_working_tree(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	working = tmp_path / "working"
	candidate = tmp_path / "candidate"
	_environment_fixture(working, source='import os\nVALUE = os.getenv("TOKEN")\n')
	copytree(working, candidate)
	(candidate / ".env.example").write_text("", encoding="utf-8")

	import quality_gate.runner as runner
	import quality_gate.runner_snapshot as runner_snapshot

	monkeypatch.setattr(runner_snapshot, "_python_scope", lambda *_args: None)
	monkeypatch.setattr(runner, "_append_snapshot_baseline_checks", lambda *_args, **_kwargs: None)
	monkeypatch.setattr(runner, "_prepare_snapshot_environment", lambda *_args, **_kwargs: None)

	verdict = runner_snapshot._check_snapshot(candidate)

	check = next(
		result
		for result in verdict.results
		if result.check_id == "python.component_1.environment_examples"
	)
	assert check.status is Status.FAILED
	assert "required environment key TOKEN" in check.findings[0].message


def _add_waiver(root: Path, target: str) -> None:
	manifest_path = root / "quality-gate.toml"
	today = date.today()
	waiver = f'''[[waivers]]
kind = "standard"
check_id = "python.component_1.environment_examples"
target = "{target}"
reason = "accepted for the fixture"
approved_by = "reviewer@example.com"
reviewed_on = "{today.isoformat()}"
expires_on = "{(today + timedelta(days=30)).isoformat()}"

'''
	manifest_path.write_text(
		manifest_path.read_text(encoding="utf-8").replace("waivers = []\n", waiver),
		encoding="utf-8",
	)
