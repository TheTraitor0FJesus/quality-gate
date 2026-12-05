"""Offline comparison of generated public documentation URLs to a release tag."""

from __future__ import annotations

import json
import re
import subprocess
import tomllib
from pathlib import Path, PurePosixPath
from typing import Any, TypeGuard
from urllib.parse import urlsplit

from . import runner as _runner
from .contract_models import DocumentationContract
from .documentation_common import failed_or_passed, finding, json_command, not_applicable, unchecked

MAX_RELEASE_TAG_LENGTH = 128
MAX_URL_PAGES = 20_000
MAX_URL_ROUTES = 40_000
_RELEASE_TAG = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")


def documentation_publication_result(
	root: Path,
	repository_root: Path,
	contract: DocumentationContract | None,
	timeout_seconds: int,
) -> _runner.CheckResult:
	check_id = "repository.documentation.publication"
	if contract is None or contract.publication is None:
		return not_applicable(check_id, "no published documentation URL inventory is declared")
	publication = contract.publication
	if publication.tag_prefix != "v":
		return unchecked(
			check_id,
			"release tag selection is fixed",
			(finding("documentation.publication.tag_prefix", "release tag prefix must be v"),),
		)
	generated, issue = json_command(
		root,
		publication.command,
		timeout_seconds,
		"renderer did not produce a readable URL inventory",
	)
	if issue:
		return unchecked(check_id, "published URL inventory could not be regenerated", issue)
	try:
		checked_in = json.loads((root / publication.inventory).read_text(encoding="utf-8"))
	except (OSError, UnicodeError, json.JSONDecodeError):
		return failed_or_passed(
			check_id,
			"published URL inventory is current",
			[finding(publication.inventory, "candidate URL inventory is missing or invalid JSON")],
		)
	if generated != checked_in:
		return failed_or_passed(
			check_id,
			"published URL inventory is current",
			[
				finding(
					publication.inventory, "candidate inventory differs from the regenerated site"
				)
			],
		)
	current, invalid = _parse_inventory(generated, publication.inventory)
	if invalid:
		return failed_or_passed(check_id, "published URL inventory is valid", invalid)
	if current is None:
		return unchecked(check_id, "published URL inventory is unavailable", ())
	return _published_baseline_result(repository_root, current, timeout_seconds)


def _latest_release_tag(root: Path, timeout: int) -> tuple[str | None, tuple[_runner.Finding, ...]]:
	with _runner.temporary_directory(root) as directory:
		try:
			result = _runner.run_probe(
				[
					"git",
					"-C",
					str(root),
					"tag",
					"--merged",
					"HEAD",
					"--list",
					"v*",
				],
				cwd=root,
				environment=_runner._safe_environment(directory),
				timeout=timeout,
			)
		except (OSError, subprocess.TimeoutExpired):
			return None, (finding("documentation", "release tags could not be read offline"),)
	if result.returncode:
		return None, (finding("documentation", "release tags could not be read offline"),)
	try:
		tags = [
			line
			for line in result.stdout.decode("utf-8").splitlines()
			if len(line) <= MAX_RELEASE_TAG_LENGTH and _RELEASE_TAG.fullmatch(line)
		]
	except UnicodeError:
		return None, (finding("documentation", "release tag list is not UTF-8"),)
	if not tags:
		return None, (finding("documentation", "no reachable published release tag is available"),)
	return max(tags, key=lambda tag: tuple(int(part) for part in tag[1:].split("."))), ()


def _git_inventory(
	root: Path, tag: str, inventory: str, timeout: int
) -> tuple[Any | None, tuple[_runner.Finding, ...]]:
	blob, issue = _git_blob(root, tag, inventory, timeout)
	if issue or blob is None:
		return None, issue
	try:
		return json.loads(blob.decode("utf-8")), ()
	except (UnicodeError, json.JSONDecodeError):
		return None, (finding(inventory, "trusted release inventory is invalid JSON"),)


def _git_blob(
	root: Path, tag: str, inventory: str, timeout: int
) -> tuple[bytes | None, tuple[_runner.Finding, ...]]:
	with _runner.temporary_directory(root) as directory:
		try:
			result = _runner.run_probe(
				["git", "-C", str(root), "show", f"{tag}:{inventory}"],
				cwd=root,
				environment=_runner._safe_environment(directory),
				timeout=timeout,
			)
		except (OSError, subprocess.TimeoutExpired):
			return None, (finding(inventory, "trusted release inventory could not be read"),)
	if result.returncode:
		return None, (finding(inventory, "trusted release inventory is missing"),)
	return result.stdout, ()


def _parse_inventory(
	value: object, source: str
) -> tuple[dict[str, Any] | None, list[_runner.Finding]]:
	if (
		not isinstance(value, dict)
		or value.get("schema") != 1
		or not isinstance(value.get("version"), str)
		or not value["version"]
	):
		return None, [finding(source, "inventory needs schema 1 and a version")]
	pages_value = value.get("pages")
	redirects_value = value.get("redirects", {})
	aliases_value = value.get("aliases", {})
	if (
		not isinstance(pages_value, list)
		or len(pages_value) > MAX_URL_PAGES
		or not isinstance(redirects_value, dict)
		or not isinstance(aliases_value, dict)
		or len(redirects_value) + len(aliases_value) > MAX_URL_ROUTES
	):
		return None, [finding(source, "inventory pages or route maps are invalid or exceed limits")]
	pages: dict[str, set[str]] = {}
	for index, page in enumerate(pages_value):
		if not isinstance(page, dict):
			return None, [finding(source, f"page {index} is not an object")]
		url, anchors = page.get("url"), page.get("anchors")
		if (
			not _valid_path(url)
			or not isinstance(anchors, list)
			or any(not isinstance(item, str) or not item for item in anchors)
		):
			return None, [finding(source, f"page {index} needs a local URL and anchor list")]
		if url in pages or len(set(anchors)) != len(anchors):
			return None, [finding(source, f"page {index} repeats a URL or anchor")]
		pages[url] = set(anchors)
	redirects, error = _routes(redirects_value, source, "redirect")
	if error:
		return None, [error]
	aliases, error = _routes(aliases_value, source, "alias", fragments=True)
	if error:
		return None, [error]
	return {
		"version": value["version"],
		"pages": pages,
		"redirects": redirects,
		"aliases": aliases,
	}, []


def _routes(
	value: dict[object, object], source: str, label: str, *, fragments: bool = False
) -> tuple[dict[str, str], _runner.Finding | None]:
	result: dict[str, str] = {}
	for key, target in value.items():
		if not _valid_path(key, fragment=fragments) or not _valid_path(target, fragment=fragments):
			return {}, finding(source, f"{label} routes must use local URL paths")
		if key in result:
			return {}, finding(source, f"{label} source is duplicated: {key}")
		result[key] = target
	return result, None


def _valid_path(value: object, *, fragment: bool = False) -> TypeGuard[str]:
	if not isinstance(value, str) or not value.startswith("/") or value.startswith("//"):
		return False
	parts = urlsplit(value)
	return (
		not parts.scheme
		and not parts.netloc
		and not parts.query
		and (fragment or not parts.fragment)
	)


def _compare_inventory(old: dict[str, Any], current: dict[str, Any]) -> list[_runner.Finding]:
	findings: list[_runner.Finding] = []
	pages: dict[str, set[str]] = current["pages"]
	redirects: dict[str, str] = current["redirects"]
	aliases: dict[str, str] = current["aliases"]
	for old_url in old["redirects"]:
		if old_url not in redirects:
			findings.append(finding(old_url, "existing compatibility redirect was removed"))
	for old_alias in old["aliases"]:
		if old_alias not in aliases:
			findings.append(finding(old_alias, "existing compatibility anchor alias was removed"))
	findings.extend(_removed_page_findings(old, pages, redirects, aliases))
	for route in redirects:
		if route in pages or _resolve_route(route, None, redirects, aliases, pages) is None:
			findings.append(
				finding(route, "redirect has a missing destination, invalid chain, or loop")
			)
	for route in aliases:
		url, _, anchor = route.partition("#")
		if not anchor or _resolve_route(url, anchor, redirects, aliases, pages) is None:
			findings.append(
				finding(route, "anchor alias has a missing destination, invalid chain, or loop")
			)
	return findings


def _resolve_route(
	url: str,
	anchor: str | None,
	redirects: dict[str, str],
	aliases: dict[str, str],
	pages: dict[str, set[str]],
) -> tuple[str, str | None] | None:
	seen: set[str] = set()
	while True:
		key = f"{url}#{anchor}" if anchor else url
		if key in seen:
			return None
		seen.add(key)
		if anchor and key in aliases:
			target = urlsplit(aliases[key])
			url, anchor = target.path, target.fragment or None
			continue
		if url in pages:
			if anchor is None or anchor in pages[url]:
				return url, anchor
			return None
		if url not in redirects:
			return None
		target = urlsplit(redirects[url])
		url = target.path
		if target.fragment:
			anchor = target.fragment


def _published_baseline_result(
	repository_root: Path,
	current: dict[str, Any],
	timeout_seconds: int,
) -> _runner.CheckResult:
	check_id = "repository.documentation.publication"
	tag, issue = _latest_release_tag(repository_root, timeout_seconds)
	if issue or tag is None:
		return unchecked(check_id, "trusted published URL baseline is unavailable", issue)
	manifest_blob, issue = _git_blob(repository_root, tag, "quality-gate.toml", timeout_seconds)
	if issue or manifest_blob is None:
		return unchecked(check_id, "trusted published manifest is unreadable", issue)
	try:
		published = tomllib.loads(manifest_blob.decode("utf-8"))
		inventory = published["documentation"]["publication"]["inventory"]
		if (
			not isinstance(inventory, str)
			or not inventory
			or PurePosixPath(inventory).is_absolute()
			or any(part in {".", "..", ""} for part in inventory.split("/"))
			or any(char in inventory for char in "\\:*?[]{}")
		):
			raise ValueError("unsafe inventory path")
	except (UnicodeError, ValueError, KeyError, TypeError):
		return unchecked(
			check_id,
			"trusted published inventory declaration is unavailable",
			(finding("quality-gate.toml", "release tag needs a valid publication inventory path"),),
		)
	baseline, issue = _git_inventory(repository_root, tag, inventory, timeout_seconds)
	if issue:
		return unchecked(check_id, "trusted published URL baseline is unreadable", issue)
	old, invalid = _parse_inventory(baseline, f"{tag}:{inventory}")
	if invalid:
		return unchecked(check_id, "trusted published URL baseline is invalid", tuple(invalid))
	if old is None:
		return unchecked(check_id, "trusted published URL baseline is unavailable", ())
	return failed_or_passed(
		check_id,
		"published URLs retain valid redirects and aliases",
		_compare_inventory(old, current),
	)


def _removed_page_findings(
	old: dict[str, Any],
	pages: dict[str, set[str]],
	redirects: dict[str, str],
	aliases: dict[str, str],
) -> list[_runner.Finding]:
	findings: list[_runner.Finding] = []
	for old_url, old_anchors in old["pages"].items():
		if old_url not in pages and old_url not in redirects:
			findings.append(
				finding(old_url, "published page moved or disappeared without a redirect")
			)
		for anchor in old_anchors:
			if old_url in pages and anchor in pages[old_url]:
				continue
			if old_url not in pages and old_url in redirects:
				destination = _resolve_route(old_url, anchor, redirects, aliases, pages)
				if destination is not None and destination[1] == anchor:
					continue
			alias_key = f"{old_url}#{anchor}"
			if alias_key not in aliases:
				findings.append(finding(alias_key, "published anchor moved without an alias"))
	return findings
