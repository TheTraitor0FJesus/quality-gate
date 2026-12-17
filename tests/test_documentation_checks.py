from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from quality_gate.checks.documentation_examples import documentation_examples_result
from quality_gate.checks.documentation_publication import documentation_publication_result
from quality_gate.checks.documentation_reference import documentation_reference_result
from quality_gate.core.contract_models import (
	DocumentationAnchorRenderer,
	DocumentationContract,
	DocumentationExamples,
	DocumentationLanguage,
	DocumentationPublication,
	DocumentationSurface,
)
from quality_gate.process.operation import GateOperation, observe_check
from quality_gate.process.temp_workspace import temporary_workspace


def test_reference_tool_execution_is_reported_by_the_operation(tmp_path: Path) -> None:
	contract = _surface(tmp_path, [_interface()])
	with GateOperation(tmp_path, "check") as operation:
		with temporary_workspace(
			tmp_path,
			workspace_registered=operation.register_workspace,
			cleanup_owner=operation.handoff_workspace,
		):
			result = observe_check(
				"repository.documentation.reference",
				"public interfaces",
				lambda: documentation_reference_result(tmp_path, contract),
				process_required=True,
			)
	assert result.status.value == "passed"
	assert result.telemetry is not None
	assert result.telemetry.disposition == "executed"
	assert operation.verdict().results[0] == result


def test_undeclared_documentation_checks_report_explicit_not_applicable(tmp_path: Path) -> None:
	results = (
		documentation_reference_result(tmp_path, None),
		documentation_examples_result(tmp_path, None, 10),
		documentation_publication_result(tmp_path, tmp_path, None, 10),
	)
	assert all(result.status.value == "not_applicable" for result in results)
	assert all(result.recovery_action for result in results)


def _surface(root: Path, records: list[dict[str, object]]) -> DocumentationContract:
	documents = root / "docs"
	documents.mkdir(parents=True, exist_ok=True)
	learn = (
		'<!-- quality-gate:concept {"id":"usage"} -->\n'
		"## Usage\n\n[`Thing`](reference.md#thing) is available.\n"
	)
	if (documents / "learn.md").exists():
		learn = (documents / "learn.md").read_text(encoding="utf-8")
	(documents / "learn.md").write_text(learn, encoding="utf-8")
	(documents / "reference.md").write_text(
		'<!-- quality-gate:reference {"id":"pkg::thing","anchor":"thing",'
		'"signature":"(value: str) -> Thing"} -->\n'
		'<a id="thing"></a>\n## Thing\n\n[Learn](learn.md#usage)\n',
		encoding="utf-8",
	)
	records = [
		{**item, "documented_signatures": []} if item.get("public") else item for item in records
	]
	command = (
		sys.executable,
		"-c",
		f"print({json.dumps({'interfaces': records})!r})",
	)
	return DocumentationContract(
		surfaces=(
			DocumentationSurface(
				name="api",
				discovery=command,
				learn=("docs/learn.md",),
				guides=(),
				quick_starts=(),
				reference=("docs/reference.md",),
			),
		)
	)


def _interface(*, signature: str | None = "(value: str) -> Thing") -> dict[str, object]:
	value: dict[str, object] = {
		"id": "pkg::thing",
		"name": "thing",
		"anchor": "thing",
		"kind": "named-export",
		"public": True,
		"mentions": ["Thing"],
	}
	if signature is not None:
		value["signature"] = signature
	return value


@pytest.mark.parametrize("dual_anchor", [False, True])
def test_reference_inventory_compares_public_ids_and_signatures(
	tmp_path: Path, dual_anchor: bool
) -> None:
	contract = _surface(
		tmp_path,
		[
			_interface(),
			{"id": "pkg::_hidden", "name": "_hidden", "kind": "named-export", "public": False},
		],
	)
	if dual_anchor:
		reference = tmp_path / "docs" / "reference.md"
		reference.write_text(
			reference.read_text(encoding="utf-8").replace(
				'<a id="thing">', '<a id="thing" name="thing">'
			),
			encoding="utf-8",
		)

	result = documentation_reference_result(tmp_path, contract)

	assert result.status.value == "passed"

	bad_contract = _surface(tmp_path, [_interface(signature="(value: int) -> Thing")])
	failed = documentation_reference_result(tmp_path, bad_contract)
	assert failed.status.value == "failed"
	assert any("signature differs" in item.message for item in failed.findings)


@pytest.mark.parametrize(
	"mutation",
	[
		"moved",
		"moved-before-heading",
		"duplicate",
		"duplicate-heading",
		"duplicate-attributes",
		"renderer",
	],
)
def test_reference_anchor_identifies_its_own_section(tmp_path: Path, mutation: str) -> None:
	contract = _surface(tmp_path, [_interface()])
	reference = tmp_path / "docs" / "reference.md"
	text = reference.read_text(encoding="utf-8")
	if mutation == "moved":
		text = text.replace('<a id="thing"></a>\n', "")
		text += '\n## Other\n<a id="thing"></a>\n'
	elif mutation == "moved-before-heading":
		text = text.replace('<a id="thing"></a>\n', "")
		text += '\n<a id="thing"></a>\n## Other\n'
	elif mutation == "duplicate":
		text += '\n## Other\n<a id="thing"></a>\n'
	elif mutation == "duplicate-heading":
		text = text.replace("## Thing", "## Thing {#thing}")
	elif mutation == "duplicate-attributes":
		text = '## Other\n<a id="thing" name="legacy"></a>\n\n' + text
	else:
		text = text.replace('<a id="thing"></a>\n', "")
		text += "\n## Other\n"
		output = {
			"schema": 1,
			"anchors": {"docs/reference.md": ["entry", "thing"]},
			"headings": {"docs/reference.md": {"2": "entry", "6": "thing"}},
		}
		contract = replace(
			contract,
			link_renderers=(
				DocumentationAnchorRenderer(
					"site",
					("docs/reference.md",),
					(sys.executable, "-c", f"print({json.dumps(output)!r})"),
				),
			),
		)
	reference.write_text(text, encoding="utf-8")
	result = documentation_reference_result(tmp_path, contract)
	assert result.status.value == "failed"
	assert any("anchor" in item.message for item in result.findings)


@pytest.mark.parametrize("separate_headings", [False, True])
def test_reference_entries_need_individual_headings(
	tmp_path: Path, separate_headings: bool
) -> None:
	other = {
		**_interface(signature=None),
		"id": "pkg::other",
		"name": "other",
		"anchor": "other",
		"mentions": ["Other"],
	}
	contract = _surface(tmp_path, [_interface(signature=None), other])
	first = '<!-- quality-gate:reference {"id":"pkg::thing","anchor":"thing"} -->\n'
	second = '<!-- quality-gate:reference {"id":"pkg::other","anchor":"other"} -->\n'
	if separate_headings:
		text = (
			first
			+ '<a id="thing"></a>\n## Thing\n[Learn](learn.md#usage)\n\n'
			+ second
			+ '<a id="other"></a>\n## Other\n[Learn](learn.md#usage)\n'
		)
	else:
		text = (
			first + second + '<a id="thing"></a>\n<a id="other"></a>\n'
			"## Thing\n[Learn](learn.md#usage)\n"
		)
	(tmp_path / "docs" / "reference.md").write_text(text, encoding="utf-8")
	result = documentation_reference_result(tmp_path, contract)
	assert result.status.value == ("passed" if separate_headings else "failed")
	if not separate_headings:
		assert any("heading" in item.message for item in result.findings)


def test_reference_accepts_a_renderer_heading_bound_to_its_entry(tmp_path: Path) -> None:
	contract = _surface(tmp_path, [_interface()])
	reference = tmp_path / "docs" / "reference.md"
	reference.write_text(
		reference.read_text(encoding="utf-8").replace('<a id="thing"></a>\n', ""),
		encoding="utf-8",
	)
	output = {
		"schema": 1,
		"anchors": {"docs/reference.md": ["thing"]},
		"headings": {"docs/reference.md": {"2": "thing"}},
	}
	contract = replace(
		contract,
		link_renderers=(
			DocumentationAnchorRenderer(
				"site",
				("docs/reference.md",),
				(sys.executable, "-c", f"print({json.dumps(output)!r})"),
			),
		),
	)
	assert documentation_reference_result(tmp_path, contract).status.value == "passed"


def test_reference_concept_link_uses_definitions_outside_its_section(tmp_path: Path) -> None:
	contract = _surface(tmp_path, [_interface()])
	path = tmp_path / "docs" / "reference.md"
	text = path.read_text(encoding="utf-8").replace("[Learn](learn.md#usage)", "[Learn][purpose]")
	path.write_text(text + "\n## Other\n\n[purpose]: learn.md#usage\n", encoding="utf-8")
	result = documentation_reference_result(tmp_path, contract)
	assert result.status.value == "passed"


@pytest.mark.parametrize(
	"mode",
	["indented-metadata", "code-heading", "setext-heading", "inline-heading", "linked-label"],
)
def test_reference_uses_actual_markdown_nodes(tmp_path: Path, mode: str) -> None:
	contract = _surface(tmp_path, [_interface()])
	reference = tmp_path / "docs" / "reference.md"
	learn = tmp_path / "docs" / "learn.md"
	text = reference.read_text(encoding="utf-8")
	if mode == "indented-metadata":
		text += '\n    <!-- quality-gate:reference {"id":"fake","anchor":"fake"} -->\n'
		learn.write_text(
			learn.read_text(encoding="utf-8")
			+ '\n    <!-- quality-gate:concept {"id":"fake"} -->\n    # Fake\n    `Thing`\n',
			encoding="utf-8",
		)
	elif mode == "code-heading":
		text = text.replace("[Learn]", "```text\n# Example heading\n```\n\n[Learn]")
	elif mode == "setext-heading":
		text = text.replace("## Thing", "Thing\n-----")
	elif mode == "inline-heading":
		learn.write_text(
			learn.read_text(encoding="utf-8").replace("## Usage", "## [Usage][u]")
			+ "\n[u]: https://example.com\n",
			encoding="utf-8",
		)
	else:
		learn.write_text(
			learn.read_text(encoding="utf-8").replace("[`Thing`]", "[Call `Thing` now]"),
			encoding="utf-8",
		)
	reference.write_text(text, encoding="utf-8")
	assert documentation_reference_result(tmp_path, contract).status.value == "passed"


def test_reference_requires_explicit_documented_declaration_classification(tmp_path: Path) -> None:
	contract = _surface(tmp_path, [_interface()])
	item = _interface()
	contract = replace(
		contract,
		surfaces=(
			replace(
				contract.surfaces[0],
				discovery=(sys.executable, "-c", f"print({json.dumps({'interfaces': [item]})!r})"),
			),
		),
	)
	result = documentation_reference_result(tmp_path, contract)
	assert result.status.value == "unchecked"
	assert any("documented_signatures" in item.message for item in result.findings)


@pytest.mark.parametrize("mode", ["renderer", "duplicate-heading"])
def test_reference_and_concepts_share_rendered_heading_identities(
	tmp_path: Path, mode: str
) -> None:
	interface = _interface()
	if mode == "renderer":
		interface.update(name="Thing", anchor="Thing")
	contract = _surface(tmp_path, [interface])
	reference = tmp_path / "docs" / "reference.md"
	learn = tmp_path / "docs" / "learn.md"
	if mode == "renderer":
		reference.write_text(
			reference.read_text(encoding="utf-8")
			.replace('"anchor":"thing"', '"anchor":"Thing"')
			.replace('<a id="thing"></a>\n', "")
			.replace("learn.md#usage", "learn.md#site-usage"),
			encoding="utf-8",
		)
		learn.write_text(
			learn.read_text(encoding="utf-8").replace("reference.md#thing", "reference.md#Thing"),
			encoding="utf-8",
		)
		output = {
			"schema": 1,
			"anchors": {"docs/learn.md": ["site-usage"], "docs/reference.md": ["Thing"]},
			"headings": {"docs/learn.md": {"2": "site-usage"}, "docs/reference.md": {"2": "Thing"}},
		}
		contract = replace(
			contract,
			link_renderers=(
				DocumentationAnchorRenderer(
					"site", ("docs/*.md",), (sys.executable, "-c", f"print({json.dumps(output)!r})")
				),
			),
		)
	else:
		learn.write_text("## Usage\n\n" + learn.read_text(encoding="utf-8"), encoding="utf-8")
		reference.write_text(
			reference.read_text(encoding="utf-8").replace("learn.md#usage", "learn.md#usage-1"),
			encoding="utf-8",
		)
	assert documentation_reference_result(tmp_path, contract).status.value == "passed"


def test_reference_check_rejects_unlinked_repeated_mentions_and_wrong_targets(
	tmp_path: Path,
) -> None:
	contract = _surface(tmp_path, [_interface()])
	learn = tmp_path / "docs" / "learn.md"
	learn.write_text(
		'<!-- quality-gate:concept {"id":"usage"} -->\n'
		"## Usage\n\n[`Thing`](reference.md#wrong) and `Thing`.\n",
		encoding="utf-8",
	)

	result = documentation_reference_result(tmp_path, contract)

	assert result.status.value == "failed"
	expected_mentions = 2
	assert len([item for item in result.findings if "mention must link" in item.message]) == (
		expected_mentions
	)


def test_reference_does_not_require_a_signature_when_none_is_documented(tmp_path: Path) -> None:
	contract = _surface(tmp_path, [_interface()])
	reference = tmp_path / "docs" / "reference.md"
	reference.write_text(
		reference.read_text(encoding="utf-8").replace(',"signature":"(value: str) -> Thing"', ""),
		encoding="utf-8",
	)
	assert documentation_reference_result(tmp_path, contract).status.value == "passed"


def test_reference_accepts_shortcut_links_on_repeated_interface_mentions(tmp_path: Path) -> None:
	contract = _surface(tmp_path, [_interface()])
	(tmp_path / "docs" / "learn.md").write_text(
		'<!-- quality-gate:concept {"id":"usage"} -->\n## Usage\n'
		"[`Thing`] and [`Thing`].\n\n[`Thing`]: reference.md#thing\n",
		encoding="utf-8",
	)
	assert documentation_reference_result(tmp_path, contract).status.value == "passed"


def test_documentation_examples_check_full_code_and_included_region(tmp_path: Path) -> None:
	docs = tmp_path / "docs"
	docs.mkdir()
	(docs / "guide.md").write_text(
		"```python\nprint(1)\n```\n\n```python include=src/example.py#sample\n```\n"
		"\n```text\noutput\n```\n",
		encoding="utf-8",
	)
	source = tmp_path / "src" / "example.py"
	source.parent.mkdir()
	source.write_text(
		"# quality-gate-region: sample\nprint(1)\n# quality-gate-region-end: sample\n",
		encoding="utf-8",
	)
	checker = (
		sys.executable,
		"-c",
		"import pathlib,sys; "
		"raise SystemExit(0 if pathlib.Path(sys.argv[1]).read_text() == 'print(1)\\n' else 1)",
		"{file}",
	)
	contract = DocumentationContract(
		surfaces=(),
		examples=DocumentationExamples(
			paths=("docs/*.md",),
			excluded_fences=("text",),
			languages=(DocumentationLanguage("py", ("python",), checker, 10),),
		),
	)

	result = documentation_examples_result(tmp_path, contract, 30)

	assert result.status.value == "passed"


def test_documentation_examples_report_unknown_languages_as_unchecked(tmp_path: Path) -> None:
	(tmp_path / "docs").mkdir()
	(tmp_path / "docs" / "guide.md").write_text("```unknown\nvalue\n```\n", encoding="utf-8")
	contract = DocumentationContract(
		surfaces=(), examples=DocumentationExamples(("docs/*.md",), ("text",), ())
	)

	result = documentation_examples_result(tmp_path, contract, 10)

	assert result.status.value == "unchecked"


def test_included_example_cannot_replace_nonempty_documented_code(tmp_path: Path) -> None:
	(tmp_path / "guide.md").write_text(
		"```python include=example.py#sample\ndef broken(\n```\n", encoding="utf-8"
	)
	(tmp_path / "example.py").write_text(
		"# quality-gate-region: sample\nVALUE = 1\n# quality-gate-region-end: sample\n",
		encoding="utf-8",
	)
	contract = DocumentationContract(
		(),
		examples=DocumentationExamples(
			("guide.md",),
			(),
			(
				DocumentationLanguage(
					"py", ("python",), (sys.executable, "-m", "py_compile", "{file}"), 10
				),
			),
		),
	)
	result = documentation_examples_result(tmp_path, contract, 10)
	assert result.status.value == "failed"
	assert result.findings[0].path == "guide.md"
	assert result.findings[0].line == 1
	assert "nonempty" in result.findings[0].message


def test_published_url_check_reads_previous_inventory_from_reachable_tag(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	root = tmp_path / "repo"
	root.mkdir()
	monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(root / "missing-global-config"))
	monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
	(root / "quality-gate.toml").write_text(
		'[documentation.publication]\ninventory = "urls.json"\n', encoding="utf-8"
	)
	subprocess.run(["git", "init", str(root)], check=True, capture_output=True)
	baseline = {
		"schema": 1,
		"version": "1.0.0",
		"pages": [{"url": "/v1/guide", "anchors": ["home"]}],
		"redirects": {},
		"aliases": {},
	}
	(root / "urls.json").write_text(json.dumps(baseline), encoding="utf-8")
	subprocess.run(
		["git", "-C", str(root), "add", "urls.json", "quality-gate.toml"],
		check=True,
		capture_output=True,
	)
	subprocess.run(
		[
			"git",
			"-C",
			str(root),
			"-c",
			"user.name=test",
			"-c",
			"user.email=test@example.com",
			"commit",
			"-m",
			"baseline",
		],
		check=True,
		capture_output=True,
	)
	subprocess.run(["git", "-C", str(root), "tag", "v1.0.0"], check=True, capture_output=True)
	current = {
		"schema": 1,
		"version": "2.0.0",
		"pages": [{"url": "/v2/guide", "anchors": ["home"]}],
		"redirects": {"/v1/guide": "/v2/guide"},
		"aliases": {},
	}
	(root / "urls.json").write_text(json.dumps(current), encoding="utf-8")
	command = (sys.executable, "-c", f"print({json.dumps(json.dumps(current))})")
	contract = DocumentationContract(
		surfaces=(), publication=DocumentationPublication("urls.json", command, "v")
	)

	result = documentation_publication_result(root, root, contract, 10)

	assert result.status.value == "passed"

	current["redirects"] = {}
	(root / "urls.json").write_text(json.dumps(current), encoding="utf-8")
	command = (sys.executable, "-c", f"print({json.dumps(json.dumps(current))})")
	broken = DocumentationContract(
		surfaces=(), publication=DocumentationPublication("urls.json", command, "v")
	)
	failed = documentation_publication_result(root, root, broken, 10)
	assert failed.status.value == "failed"


@pytest.mark.parametrize("value", [None, 42, 1.5, "reference.md#thing"])
def test_reference_mentions_require_string_href(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch, value: str | int | float | None
) -> None:
	from markdown_it.token import Token

	from quality_gate.checks import documentation_reference

	(tmp_path / "reference.md").write_text("## Thing\n", encoding="utf-8")
	block = Token("inline", "", 0, map=[0, 1])
	block.children = [
		Token("link_open", "a", 1, attrs={"href": value} if value is not None else {}),
		Token("code_inline", "code", 0, content="Thing"),
		Token("link_close", "a", -1),
	]
	monkeypatch.setattr(documentation_reference, "markdown_tokens", lambda _: [block])
	findings = documentation_reference._file_interface_mentions(
		tmp_path,
		"learn.md",
		"",
		{"Thing": "thing"},
		{"thing": ("reference.md", {"anchor": "thing"})},
	)
	assert bool(findings) == (not isinstance(value, str))


@pytest.mark.parametrize("kind", ["link_open", "image"])
@pytest.mark.parametrize("value", [None, 42, 1.5, "target.md"])
def test_links_accept_only_string_attributes(
	monkeypatch: pytest.MonkeyPatch, kind: str, value: str | int | float | None
) -> None:
	from markdown_it.token import Token

	from quality_gate.checks import documentation_links

	attribute = "href" if kind == "link_open" else "src"
	block = Token("inline", "", 0, map=[0, 1])
	block.children = [Token(kind, "", 0, attrs={attribute: value} if value is not None else {})]
	monkeypatch.setattr(documentation_links, "markdown_tokens", lambda _: [block])
	assert documentation_links._links("") == ([(1, value)] if isinstance(value, str) else [])
