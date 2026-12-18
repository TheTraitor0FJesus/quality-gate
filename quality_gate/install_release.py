"""Bind a Linux archive to the immutable provider publication and its source."""

from __future__ import annotations

import hashlib
import json
import re
import sys
import tomllib
import urllib.request
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from .ci.ci_release import MAX_ARCHIVE_BYTES, _trusted_asset_digest, verify_release_asset
from .core.release_contract import validate_compatible_inventory
from .environments.distribution import load_release_manifest, verify_release
from .publishing.publication import VERSION
from .publishing.publication_evidence import positive, record

PROVIDER = "TheTraitor0FJesus/quality-gate"
API = f"https://api.github.com/repos/{PROVIDER}"
METADATA_LIMIT = 1024 * 1024
LAUNCHER_LIMIT = 8 * 1024 * 1024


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


@dataclass(frozen=True)
class Publication:
	tag: str
	metadata: dict[str, object]
	digest: str
	source_sha: str

	@property
	def name(self) -> str:
		return f"quality-gate-{self.tag}-Linux.zip"

	def launcher_update(self, current: bytes) -> bytes | None:
		name = "quality-gate.pyz"
		expected = _trusted_asset_digest(self.metadata, self.tag, name, PROVIDER)
		if hashlib.sha256(current).hexdigest() == expected:
			return None
		url = f"https://github.com/{PROVIDER}/releases/download/{self.tag}/{name}"
		content = _get(url, LAUNCHER_LIMIT)
		if hashlib.sha256(content).hexdigest() != expected:
			raise ValueError("launcher digest mismatch")
		return content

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
	sha = _api(f"/commits/refs/tags/{tag}").get("sha")
	if not isinstance(sha, str) or not re.fullmatch("[0-9a-f]{40}", sha):
		raise ValueError("invalid tag source SHA")
	name = f"quality-gate-{tag}-Linux.zip"
	digest = _trusted_asset_digest(metadata, tag, name, PROVIDER)
	sys.stderr.write(
		f"{datetime.now(UTC).isoformat()} {tag} release {identity} source {sha}: "
		f"{name} sha256:{digest}\n"
	)
	return Publication(tag, metadata, digest, sha)
