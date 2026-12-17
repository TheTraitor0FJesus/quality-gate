from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from quality_gate.checks.documentation_publication import documentation_publication_result
from quality_gate.core.contract_models import DocumentationContract, DocumentationPublication


@pytest.mark.parametrize("selector", ["prefix", "inventory"])
def test_candidate_cannot_select_an_older_or_unrelated_baseline(
	tmp_path: Path, selector: str
) -> None:
	def git(*arguments: str) -> None:
		environment = os.environ | {
			"GIT_CONFIG_GLOBAL": str(tmp_path / "missing-global-config"),
			"GIT_CONFIG_NOSYSTEM": "1",
		}
		subprocess.run(
			["git", "-C", str(tmp_path), *arguments],
			check=True,
			capture_output=True,
			env=environment,
		)

	git("init")
	empty = {"schema": 1, "version": "0.0.0", "pages": [], "redirects": {}, "aliases": {}}
	(tmp_path / "quality-gate.toml").write_text(
		'[documentation.publication]\ninventory = "urls.json"\n', encoding="utf-8"
	)
	(tmp_path / "urls.json").write_text(json.dumps(empty), encoding="utf-8")
	(tmp_path / "decoy.json").write_text(json.dumps(empty), encoding="utf-8")
	git("add", ".")
	git("-c", "user.name=test", "-c", "user.email=test@example.com", "commit", "-m", "v0")
	git("tag", "v0.0.0")
	previous = dict(empty, version="1.0.0", pages=[{"url": "/required", "anchors": []}])
	(tmp_path / "urls.json").write_text(json.dumps(previous), encoding="utf-8")
	git("add", ".")
	git("-c", "user.name=test", "-c", "user.email=test@example.com", "commit", "-m", "v1")
	git("tag", "v1.0.0")
	path = "decoy.json" if selector == "inventory" else "urls.json"
	(tmp_path / path).write_text(json.dumps(empty), encoding="utf-8")
	contract = DocumentationContract(
		(),
		publication=DocumentationPublication(
			path,
			(sys.executable, "-c", f"print({json.dumps(empty)!r})"),
			"v0.0.0" if selector == "prefix" else "v",
		),
	)
	result = documentation_publication_result(tmp_path, tmp_path, contract, 10)
	assert result.status.value != "passed"
	assert any(
		"prefix" in item.message or "without a redirect" in item.message for item in result.findings
	)


@pytest.mark.parametrize(
	"mutation, status, message",
	[
		("valid", "passed", None),
		("no-redirect", "failed", "without a redirect"),
		("no-alias", "failed", "without an alias"),
		("bad-destination", "failed", "missing destination"),
		("loop", "failed", "loop"),
		("stale", "failed", "differs from the regenerated"),
		("removed-redirect", "failed", "existing compatibility redirect"),
		("removed-alias", "failed", "existing compatibility anchor alias"),
		("missing-tag", "unchecked", "no reachable published release tag"),
		("candidate-baseline", "failed", "without a redirect"),
		("removed-publication", "failed", "publication declaration was removed"),
		("removed-documentation", "failed", "publication declaration was removed"),
		("unpublished", "not_applicable", None),
		("pre-gate", "not_applicable", None),
	],
)
def test_published_routes_preserve_previous_release_navigation(
	tmp_path: Path, mutation: str, status: str, message: str | None
) -> None:
	def git(*arguments: str) -> None:
		environment = os.environ | {
			"GIT_CONFIG_GLOBAL": str(tmp_path / "missing-global-config"),
			"GIT_CONFIG_NOSYSTEM": "1",
		}
		subprocess.run(
			["git", "-C", str(tmp_path), *arguments],
			check=True,
			capture_output=True,
			env=environment,
		)

	git("init")
	previous = {
		"schema": 1,
		"version": "1.0.0",
		"pages": [{"url": "/old", "anchors": ["old-heading"]}],
		"redirects": {"/ancient": "/old"},
		"aliases": {"/old#ancient-heading": "/old#old-heading"},
	}
	manifest = {
		"pre-gate": None,
		"unpublished": '[repository]\nname = "internal"\n',
	}.get(mutation, '[documentation.publication]\ninventory = "urls.json"\n')
	if manifest is not None:
		(tmp_path / "quality-gate.toml").write_text(manifest, encoding="utf-8")
	(tmp_path / "urls.json").write_text(json.dumps(previous), encoding="utf-8")
	git("add", ".")
	git("-c", "user.name=test", "-c", "user.email=test@example.com", "commit", "-m", "published")
	if mutation != "missing-tag":
		git("tag", "v1.0.0")
	redirects = {"/old": "/parent", "/ancient": "/old"}
	aliases = {
		"/old#old-heading": "/parent#new-heading",
		"/old#ancient-heading": "/old#old-heading",
	}
	current = {
		"schema": 1,
		"version": "2.0.0",
		"pages": [{"url": "/parent", "anchors": ["new-heading"]}],
		"redirects": redirects,
		"aliases": aliases,
	}
	removals = {
		"no-redirect": (redirects, "/old"),
		"candidate-baseline": (redirects, "/old"),
		"no-alias": (aliases, "/old#old-heading"),
		"removed-redirect": (redirects, "/ancient"),
		"removed-alias": (aliases, "/old#ancient-heading"),
	}
	if mutation in removals:
		routes, key = removals[mutation]
		del routes[key]
	elif mutation == "bad-destination":
		aliases["/old#old-heading"] = "/missing#heading"
	elif mutation == "loop":
		redirects["/old"] = "/ancient"
	(tmp_path / "urls.json").write_text(json.dumps(current), encoding="utf-8")
	if mutation == "candidate-baseline":
		git("add", "urls.json")
		git(
			"-c",
			"user.name=test",
			"-c",
			"user.email=test@example.com",
			"commit",
			"-m",
			"replace inventory",
		)
	generated = previous if mutation == "stale" else current
	contract: DocumentationContract | None = DocumentationContract(
		(),
		publication=DocumentationPublication(
			"urls.json",
			(sys.executable, "-c", f"print({json.dumps(generated)!r})"),
			"v",
		),
	)
	contract = {
		"removed-publication": DocumentationContract(()),
		"removed-documentation": None,
		"unpublished": None,
		"pre-gate": None,
	}.get(mutation, contract)
	result = documentation_publication_result(tmp_path, tmp_path, contract, 10)
	assert result.status.value == status
	if message:
		assert any(message in item.message for item in result.findings)
