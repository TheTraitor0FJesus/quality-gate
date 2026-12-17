from __future__ import annotations

import json
import subprocess
import sys
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from quality_gate.checks.documentation_examples import documentation_examples_result
from quality_gate.checks.documentation_reference import documentation_reference_result
from quality_gate.checks.integrity import documentation_link_result
from quality_gate.core import reporting
from quality_gate.core.contract_models import (
	DocumentationAnchorRenderer,
	DocumentationContract,
	DocumentationExamples,
	DocumentationLanguage,
	DocumentationSurface,
)
from quality_gate.core.contracts import Manifest, load_manifest
from quality_gate.environments import admission, launcher
from quality_gate.environments.distribution import ReleaseFile, ReleaseManifest
from quality_gate.execution import runner, runner_domain
from quality_gate.process.snapshot import candidate_snapshot


@pytest.mark.parametrize("mode", ["check", "audit"])
def test_staged_documentation_contract_runs_through_gate_entry_points(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
	monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "missing-global-config"))
	monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
	monkeypatch.setattr(admission, "gate_admission", nullcontext)
	(tmp_path / "app").mkdir()
	(tmp_path / "app" / "main.py").write_text("VALUE = 1\n", encoding="utf-8")
	manifest = (Path(__file__).parent / "fixtures" / "valid" / "quality-gate.toml").read_text(
		encoding="utf-8"
	)
	manifest = manifest.replace("v2.0.1", "v5.2.0")
	manifest += """
[[documentation.surfaces]]
name = "api"
discovery = ["{python:app}", "-c", "import json; print(json.dumps({'interfaces': []}))"]
learn = ["learn.md"]
reference = ["reference.md"]

[documentation.examples]
paths = ["guide.md"]
excluded_fences = []

[[documentation.examples.languages]]
name = "python"
fences = ["python"]
command = ["{python:app}", "-m", "py_compile", "{file}"]

[documentation.publication]
inventory = "urls.json"
command = ["{python:app}", "-c", "from pathlib import Path; print(Path('urls.json').read_text())"]
"""
	(tmp_path / "quality-gate.toml").write_text(manifest, encoding="utf-8")
	(tmp_path / "learn.md").write_text(
		'<!-- quality-gate:concept {"id":"usage"} -->\n# Usage\n', encoding="utf-8"
	)
	(tmp_path / "reference.md").write_text("# Reference\n", encoding="utf-8")
	(tmp_path / "guide.md").write_text("```python\nVALUE = 1\n```\n", encoding="utf-8")
	inventory = {
		"schema": 1,
		"version": "1.0.0",
		"pages": [{"url": "/guide", "anchors": []}],
		"redirects": {},
		"aliases": {},
	}
	(tmp_path / "urls.json").write_text(json.dumps(inventory), encoding="utf-8")
	_git(tmp_path, "init")
	_git(tmp_path, "add", ".")
	_git(
		tmp_path,
		"-c",
		"user.name=test",
		"-c",
		"user.email=test@example.com",
		"commit",
		"-m",
		"release",
	)
	_git(tmp_path, "tag", "v1.0.0")
	# Preparation owns cache validation; keep the staged snapshot, bindings and tool processes real.
	prepared = SimpleNamespace(
		policy_root=runner_domain.POLICY_DIR.parent.parent,
		release_manifest=ReleaseManifest(
			"v5.2.0", (ReleaseFile("quality_gate.whl", "a" * 64),), ()
		),
		runtimes=(SimpleNamespace(python=Path(sys.executable), current=True),),
	)
	monkeypatch.setattr(launcher, "prepare", lambda *args, **kwargs: prepared)
	entry_point = runner.check if mode == "check" else runner.audit
	verdict = entry_point(tmp_path)
	documents = {
		item.check_id: item
		for item in verdict.results
		if item.check_id.startswith("repository.documentation.")
	}
	for suffix in ("reference", "examples", "publication"):
		result = documents[f"repository.documentation.{suffix}"]
		assert result.status.value == "passed", result
		assert result.telemetry is not None and result.telemetry.disposition == "executed"
		report = reporting.render(verdict, verbose=True)
		assert f"repository.documentation.{suffix}: passed" in report
	(tmp_path / "guide.md").write_text("```python\ndef broken(\n```\n", encoding="utf-8")
	_git(tmp_path, "add", "guide.md")
	(tmp_path / "guide.md").write_text("```python\nVALUE = 1\n```\n", encoding="utf-8")
	failed = entry_point(tmp_path)
	examples = next(
		item for item in failed.results if item.check_id == "repository.documentation.examples"
	)
	assert examples.status.value == "failed"
	assert examples.findings[0].path == "guide.md"
	assert "repository.documentation.examples: failed" in reporting.render(failed)


def _git(root: Path, *arguments: str) -> None:
	subprocess.run(["git", "-C", str(root), *arguments], check=True, capture_output=True)


def _manifest(root: Path) -> Manifest:
	(root / "quality-gate.toml").write_text(
		'[quality]\nschema = 2\npolicy_release = "v5.1.0"\n'
		'[repository]\nname = "docs"\ndomains = ["repository"]\n'
		'required_documents = ["README.md"]\n',
		encoding="utf-8",
	)
	return load_manifest(root)


@pytest.mark.parametrize(
	"markdown,status",
	[
		("[Read](\nmissing.md)\n", "failed"),
		("    [example](missing.md)\n", "passed"),
		("\\[example](missing.md)\n", "passed"),
		("`[example](missing.md)`\n", "passed"),
		("[`Thing`]\n\n[`Thing`]: missing.md\n", "failed"),
	],
)
def test_link_check_uses_markdown_structure(tmp_path: Path, markdown: str, status: str) -> None:
	manifest = _manifest(tmp_path)
	(tmp_path / "README.md").write_text(markdown, encoding="utf-8")
	result = documentation_link_result(tmp_path, manifest)
	assert result.status.value == status
	if status == "failed":
		assert any("missing.md" in item.message for item in result.findings)


def test_link_requires_the_actual_relative_path(tmp_path: Path) -> None:
	manifest = _manifest(tmp_path)
	(tmp_path / "guide.md").write_text("# Guide\n", encoding="utf-8")
	readme = tmp_path / "README.md"
	readme.write_text("[Guide](guide)\n", encoding="utf-8")
	result = documentation_link_result(tmp_path, manifest)
	assert result.status.value == "failed"
	assert result.findings[0].line == 1
	assert "target does not exist" in result.findings[0].message
	readme.write_text("[Guide](guide.md#guide)\n", encoding="utf-8")
	assert documentation_link_result(tmp_path, manifest).status.value == "passed"


@pytest.mark.parametrize(
	"heading,wrong",
	[
		("[Usage][u]", "usageu"),
		("<em>Usage</em>", "emusageem"),
		("`_Usage_`", "usage"),
	],
)
def test_heading_fragments_use_rendered_inline_text(
	tmp_path: Path, heading: str, wrong: str
) -> None:
	manifest = _manifest(tmp_path)
	path = tmp_path / "README.md"
	anchor = "_usage_" if heading.startswith("`") else "usage"
	text = f"# {heading}\n\n# {heading}\n\n[u]: https://example.com\n\n"
	path.write_text(text + f"[One](#{anchor}) [Two](#{anchor}-1)\n", encoding="utf-8")
	assert documentation_link_result(tmp_path, manifest).status.value == "passed"
	path.write_text(text + f"[Wrong](#{wrong})\n", encoding="utf-8")
	result = documentation_link_result(tmp_path, manifest)
	assert result.status.value == "failed"
	expected_line = 7
	assert result.findings[0].line == expected_line
	assert f"#{wrong}" in result.findings[0].message


@pytest.mark.parametrize(
	"markdown,status",
	[
		("> ```python\n> def broken(\n> ```\n", "failed"),
		("    def broken(\n", "unchecked"),
	],
)
def test_example_check_covers_container_and_indented_blocks(
	tmp_path: Path, markdown: str, status: str
) -> None:
	(tmp_path / "README.md").write_text(markdown, encoding="utf-8")
	contract = DocumentationContract(
		(),
		examples=DocumentationExamples(
			("README.md",),
			("text",),
			(
				DocumentationLanguage(
					"py", ("python",), (sys.executable, "-m", "py_compile", "{file}"), 10
				),
			),
		),
	)
	result = documentation_examples_result(tmp_path, contract, 10)
	assert result.status.value == status
	assert result.findings


def test_links_use_staged_target_and_fragment_despite_worktree_repairs(tmp_path: Path) -> None:
	manifest = _manifest(tmp_path)
	_git(tmp_path, "init")
	(tmp_path / "README.md").write_text("[Read](target.md#expected)\n", encoding="utf-8")
	(tmp_path / "target.md").write_text("# Different\n", encoding="utf-8")
	_git(tmp_path, "add", ".")
	(tmp_path / "target.md").write_text("# Expected\n", encoding="utf-8")
	with candidate_snapshot(tmp_path) as snapshot:
		result = documentation_link_result(snapshot.root, manifest)
		assert result.status.value == "failed"
		assert result.findings[0].path == "README.md"
		assert result.findings[0].line == 1
		assert "target.md#expected" in result.findings[0].message
	_git(tmp_path, "add", "target.md")
	(tmp_path / "target.md").unlink()
	with candidate_snapshot(tmp_path) as snapshot:
		assert documentation_link_result(snapshot.root, manifest).status.value == "passed"
	_git(tmp_path, "add", "target.md")
	with candidate_snapshot(tmp_path) as snapshot:
		assert documentation_link_result(snapshot.root, manifest).status.value == "failed"


def test_links_use_renderer_ids_and_ignore_comments(tmp_path: Path) -> None:
	manifest = _manifest(tmp_path)
	(tmp_path / "README.md").write_text(
		"# `Thing`\n\n[Read](#rendered-Thing)\n<!-- [not a link](absent.md) -->\n",
		encoding="utf-8",
	)
	command = (
		sys.executable,
		"-c",
		'print(\'{"schema":1,"anchors":{"README.md":["rendered-Thing"]}}\')',
	)
	manifest = replace(
		manifest,
		documentation=DocumentationContract(
			surfaces=(),
			link_renderers=(DocumentationAnchorRenderer("site", ("README.md",), command),),
		),
	)
	assert documentation_link_result(tmp_path, manifest).status.value == "passed"
	assert manifest.documentation is not None
	bad = replace(manifest.documentation.link_renderers[0], command=("missing-docs-renderer",))
	manifest = replace(
		manifest, documentation=replace(manifest.documentation, link_renderers=(bad,))
	)
	assert documentation_link_result(tmp_path, manifest).status.value == "unchecked"


@pytest.mark.parametrize(
	"mutation, expected",
	[
		("add", "missing a Reference entry"),
		("remove", "not a public interface"),
		("rename", "missing a Reference entry"),
		("duplicate", "repeats interface id"),
		("signature", "signature differs"),
		("documented-signature", "signature differs"),
		("learn-link", "no valid Learn concept link"),
	],
)
def test_reference_compares_manual_entries_to_source_ast(
	tmp_path: Path, mutation: str, expected: str
) -> None:
	source = "def Thing(value: str) -> str:\n    return value\n\ndef _private():\n    pass\n"
	(tmp_path / "api.py").write_text(source, encoding="utf-8")
	(tmp_path / "discover.py").write_text(
		"import ast,json,pathlib\n"
		"from markdown_it import MarkdownIt\n"
		'tree=ast.parse(pathlib.Path("api.py").read_text())\n'
		'items=[{"id": "api::"+n.name, "name":n.name, "kind":"named-export", '
		'"public":not n.name.startswith("_"), "anchor":n.name, '
		'"signature":ast.unparse(n.args)+" -> "+ast.unparse(n.returns) if n.returns else None} '
		"for n in tree.body if isinstance(n,ast.FunctionDef)]\n"
		'documented=[n for token in MarkdownIt("commonmark").parse('
		'pathlib.Path("reference.md").read_text()) if token.type=="fence" '
		"for n in ast.parse(token.content).body if isinstance(n,ast.FunctionDef)]\n"
		'for item in items: item["documented_signatures"]=[ast.unparse(n.args)+" -> "'
		'+ast.unparse(n.returns) for n in documented if n.name==item["name"]]\n'
		'print(json.dumps({"interfaces":items}))\n',
		encoding="utf-8",
	)
	entry = (
		'<!-- quality-gate:reference {"id":"api::Thing","anchor":"Thing",'
		'"signature":"value: str -> str"} -->\n'
	)
	reference = (
		entry + '<a id="Thing"></a>\n## Thing\n\n[Purpose](learn.md#purpose)\n\n'
		"```python\ndef Thing(value: str) -> str: ...\n```\n"
	)
	(tmp_path / "reference.md").write_text(reference, encoding="utf-8")
	(tmp_path / "learn.md").write_text(
		'<!-- quality-gate:concept {"id":"purpose"} -->\n## Purpose\n'
		"[`Thing`](reference.md#Thing) and `_private`.\n",
		encoding="utf-8",
	)
	(tmp_path / "AGENTS.md").write_text("Use `Thing` privately.\n", encoding="utf-8")
	contract = DocumentationContract(
		(
			DocumentationSurface(
				"api",
				(sys.executable, "discover.py"),
				("learn.md",),
				(),
				(),
				("reference.md",),
			),
		)
	)
	assert documentation_reference_result(tmp_path, contract).status.value == "passed"
	if mutation == "add":
		source += "def Other():\n    pass\n"
	elif mutation == "remove":
		source = ""
	elif mutation == "rename":
		source = source.replace("Thing", "Other")
	elif mutation == "duplicate":
		reference += entry
	elif mutation == "signature":
		source = source.replace("value: str", "value: int")
	elif mutation == "documented-signature":
		reference = reference.replace("def Thing(value: str)", "def Thing(value: int)")
	elif mutation == "learn-link":
		reference = reference.replace("learn.md#purpose", "learn.md#absent")
	(tmp_path / "api.py").write_text(source, encoding="utf-8")
	(tmp_path / "reference.md").write_text(reference, encoding="utf-8")
	result = documentation_reference_result(tmp_path, contract)
	assert result.status.value == "failed"
	assert any(expected in item.message for item in result.findings)


@pytest.mark.parametrize(
	"program, status",
	[
		('from pathlib import Path\nPath("SIDE_EFFECT").touch()\n', "passed"),
		("def incomplete(\n", "failed"),
	],
)
def test_examples_compile_complete_folded_setup_without_execution(
	tmp_path: Path, program: str, status: str
) -> None:
	(tmp_path / "guide.md").write_text(
		"<details>\n<summary>Setup</summary>\n\n```python\n" + program + "```\n</details>\n",
		encoding="utf-8",
	)
	contract = DocumentationContract(
		(),
		DocumentationExamples(
			("guide.md",),
			(),
			(
				DocumentationLanguage(
					"py",
					("python",),
					(sys.executable, "-m", "py_compile", "{file}"),
					10,
				),
			),
		),
	)
	assert documentation_examples_result(tmp_path, contract, 30).status.value == status
	assert not (tmp_path / "SIDE_EFFECT").exists()


@pytest.mark.parametrize(
	"code, status",
	[
		("from api import Thing\nresult: str = Thing('ok')\n", "passed"),
		("from api import Thing\nresult: str = Thing(42)\n", "failed"),
		("from missing_documentation_module import Thing\n", "failed"),
		("result = Thing('no context')\n", "failed"),
	],
)
def test_examples_typecheck_candidate_imports_and_required_context(
	tmp_path: Path, code: str, status: str
) -> None:
	(tmp_path / "api.py").write_text(
		"def Thing(value: str) -> str:\n    return value\n", encoding="utf-8"
	)
	(tmp_path / "guide.md").write_text("```python\n" + code + "```\n", encoding="utf-8")
	contract = DocumentationContract(
		(),
		DocumentationExamples(
			("guide.md",),
			(),
			(
				DocumentationLanguage(
					"py",
					("python",),
					(sys.executable, "-m", "mypy", "--no-incremental", "{file}"),
					30,
				),
			),
		),
	)
	result = documentation_examples_result(tmp_path, contract, 30)
	assert result.status.value == status


def test_non_export_surface_discovers_cli_options_from_parser_registrations(tmp_path: Path) -> None:
	(tmp_path / "commands.py").write_text(
		"import argparse,json\n"
		"parser=argparse.ArgumentParser(add_help=False)\n"
		'parser.add_argument("--verbose",action="store_true")\n'
		'print(json.dumps({"interfaces":[{"id":"tool::"+flag,"name":flag,"public":True,'
		'"kind":"cli-option","anchor":"verbose","documented_signatures":[]} '
		"for action in parser._actions "
		"for flag in action.option_strings]}))\n",
		encoding="utf-8",
	)
	(tmp_path / "reference.md").write_text(
		'<!-- quality-gate:reference {"id":"tool::--verbose","anchor":"verbose"} -->\n'
		"## Verbose\n[Explanation](learn.md#logging)\n",
		encoding="utf-8",
	)
	(tmp_path / "learn.md").write_text(
		'<!-- quality-gate:concept {"id":"logging"} -->\n## Logging\n'
		"[`--verbose`](reference.md#verbose) enables logs.\n",
		encoding="utf-8",
	)
	contract = DocumentationContract(
		(
			DocumentationSurface(
				"cli",
				(sys.executable, "commands.py"),
				("learn.md",),
				(),
				(),
				("reference.md",),
			),
		)
	)
	assert documentation_reference_result(tmp_path, contract).status.value == "passed"
	(tmp_path / "commands.py").unlink()
	result = documentation_reference_result(tmp_path, contract)
	assert result.status.value == "unchecked"
	assert "discovery is unavailable" in result.summary
