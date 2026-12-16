"""Bind a Linux archive to the immutable provider publication and its source."""

from __future__ import annotations

import json
import platform
import re
import sys
import tomllib
import urllib.request
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .ci_release import MAX_ARCHIVE_BYTES, _trusted_asset_digest, verify_release_asset
from .distribution import load_release_manifest, verify_release
from .publication import VERSION
from .publication_config import strings, validate_config
from .publication_evidence import positive, record, records
from .publication_flow_support import RECEIPT_MARKER
from .release_contract import validate_compatible_inventory

PROVIDER = "TheTraitor0FJesus/quality-gate"
API = f"https://api.github.com/repos/{PROVIDER}"
METADATA_LIMIT = 1024 * 1024


def exact(value: object) -> str:
	if not isinstance(value, str) or not value.startswith("v") or not VERSION.fullmatch(value[1:]):
		raise ValueError("specify an exact vMAJOR.MINOR.PATCH release")
	if tuple(map(int, value[1:].split("."))) < (5, 1, 0):
		raise ValueError(f"unsupported release {value}; requires v5.1.0 or later")
	return value


def local_tag(source: Path) -> str:
	if source.is_symlink():
		raise ValueError("unsafe symbolic link for release source")
	if source.is_dir():
		return exact(load_release_manifest(source).version)
	if not source.is_file():
		raise ValueError("provide a release directory or ZIP")
	try:
		with zipfile.ZipFile(source) as bundle:
			if bundle.getinfo("release.toml").file_size > METADATA_LIMIT:
				raise ValueError("oversized release manifest")
			return exact(tomllib.loads(bundle.read("release.toml").decode())["release"]["version"])
	except (KeyError, TypeError, zipfile.BadZipFile) as error:
		raise ValueError("invalid release ZIP or manifest") from error


def _get(url: str, limit: int = METADATA_LIMIT) -> bytes:
	with urllib.request.urlopen(url, timeout=90) as response:
		data = response.read(limit + 1)
	if len(data) > limit:
		raise ValueError(f"oversized response from {url}")
	return bytes(data)


def _api(path: str) -> dict[str, object]:
	return record(json.loads(_get(API + path)), path)


def _receipt(metadata: dict[str, object]) -> dict[str, object]:
	body = metadata.get("body")
	if not isinstance(body, str) or body.count(RECEIPT_MARKER) != 1 or not body.endswith("-->\n"):
		raise ValueError("missing retained publication receipt")
	return record(json.loads(body.split(RECEIPT_MARKER)[1][:-4]), "receipt")


def _source(tag: str, receipt: dict[str, object]) -> tuple[str, dict[str, object]]:
	candidate = record(receipt.get("candidate"), "receipt candidate")
	verification = record(receipt.get("verification"), "receipt verification")
	sha = _api(f"/commits/{tag}").get("sha")
	if (
		not isinstance(sha, str)
		or not re.fullmatch("[0-9a-f]{40}", sha)
		or receipt.get("schema") != 1
		or candidate.get("repository") != PROVIDER
		or candidate.get("provider_repository") != PROVIDER
		or candidate.get("version") != tag[1:]
		or candidate.get("source_sha") != sha
		or candidate.get("provider_sha") != sha
		or verification.get("provider_sha") != sha
	):
		raise ValueError("publication receipt conflicts with tag source")
	base = f"https://raw.githubusercontent.com/{PROVIDER}/{sha}/.release"
	version = tomllib.loads(_get(f"{base}/version.toml").decode())
	config = tomllib.loads(_get(f"{base}/publisher.toml").decode())
	validate_config(config)
	if version.get("version") != tag[1:] or config != candidate.get("config"):
		raise ValueError("published version or publisher differs from source")
	producers = records(config["producers"], "producers")
	positive(verification.get("run_id"), "run ID")
	proofs = records(verification.get("producers"), "producer proofs")
	if [p.get("producer") for p in proofs] != [p["name"] for p in producers]:
		raise ValueError("incomplete producer verification")
	for proof in proofs:
		positive(proof.get("job_id"), "job_id")
		positive(proof.get("artifact_id"), "artifact_id")
		attempt = positive(proof.get("attempt"), "attempt")
		if attempt != positive(
			proof.get("artifact_attempt"), "artifact_attempt"
		) or attempt > positive(proof.get("latest_attempt"), "latest_attempt"):
			raise ValueError("inconsistent producer attempts")
		if not re.fullmatch("[0-9a-f]{64}", str(proof.get("digest"))):
			raise ValueError("invalid producer digest")
	return sha, config


@dataclass(frozen=True)
class Publication:
	tag: str
	metadata: dict[str, object]
	digest: str
	source_sha: str

	@property
	def name(self) -> str:
		return f"quality-gate-{self.tag}-Linux.zip"

	def extract(self, workspace: Path, source: Path | None = None) -> Path:
		metadata = workspace / "metadata.json"
		metadata.write_text(json.dumps(self.metadata), encoding="utf-8")
		archive = workspace / "release.zip"
		if source is None or source.is_dir():
			url = f"https://github.com/{PROVIDER}/releases/download/{self.tag}/{self.name}"
			archive.write_bytes(_get(url, MAX_ARCHIVE_BYTES))
		else:
			with source.open("rb") as stream:
				archive.write_bytes(stream.read(MAX_ARCHIVE_BYTES + 1))
		wheel = verify_release_asset(
			metadata,
			archive,
			workspace / "release",
			expected_release=self.tag,
			expected_name=self.name,
			expected_source=self.source_sha,
		)
		root = workspace / "release"
		manifest = load_release_manifest(root)
		validate_compatible_inventory(
			self.tag[1:],
			[(item.path, item.kind) for item in manifest.files],
			[(tool.name, tool.version, tool.path) for tool in manifest.tools],
			platform="linux",
			actual_paths=[p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()],
		)
		if source and source.is_dir():
			if any(path.is_symlink() for path in source.rglob("*")):
				raise ValueError("unsafe link in local release")
			if verify_release(source) != manifest:
				raise ValueError("local release differs from published inventory")
		return wheel


def resolve(version: str | None) -> Publication:
	if platform.machine() != "x86_64":
		raise ValueError("the Linux release requires x86_64")
	latest = _api("/releases/latest") if version is None else None
	tag = exact(latest.get("tag_name") if latest is not None else version)
	metadata = _api(f"/releases/tags/{tag}")
	identity = positive(metadata.get("id"), "release ID")
	for item in (metadata, latest or metadata):
		if (
			item.get("id") != identity
			or item.get("tag_name") != tag
			or item.get("immutable") is not True
			or item.get("draft") is not False
			or item.get("prerelease") is not False
		):
			raise ValueError("expected the exact stable immutable release")
	receipt = _receipt(metadata)
	sha, config = _source(tag, receipt)
	names = [
		name.replace("{version}", tag[1:])
		for producer in records(config["producers"], "producers")
		for name in strings(producer["deliverables"], "deliverables")
	]
	assets = records(metadata.get("assets"), "assets")
	deliveries = records(receipt.get("deliverables"), "deliverables")
	if len(assets) != len(names) or len(deliveries) != len(names):
		raise ValueError("publication inventory differs from source")
	digests = {name: _trusted_asset_digest(metadata, tag, name, PROVIDER) for name in names}
	if (
		len(digests) != len(names)
		or any(
			d.get("kind") != "archive" or d.get("sha256") != digests.get(str(d.get("name")))
			for d in deliveries
		)
		or {str(d.get("name")) for d in deliveries} != set(names)
	):
		raise ValueError("asset digest differs from publication receipt")
	name = f"quality-gate-{tag}-Linux.zip"
	if name not in digests:
		raise ValueError("missing Linux archive")
	sys.stderr.write(
		f"{datetime.now(UTC).isoformat()} {tag} release {identity} source {sha}: "
		f"{name} sha256:{digests[name]}\n"
	)
	return Publication(tag, metadata, digests[name], sha)
