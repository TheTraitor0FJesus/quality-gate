"""Executable contract tests for immutable CI release verification."""

from __future__ import annotations

import hashlib
import json
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest

from quality_gate.ci import ci_release
from quality_gate.core.release_contract import (
	UNIFIED_RELEASE_POLICY_FILES,
	release_dependencies,
	release_tools,
)
from quality_gate.execution import runner_domain

RELEASE = "v2.0.0"
ASSET = f"quality-gate-{RELEASE}-Linux.zip"
REPOSITORY = "TheTraitor0FJesus/quality-gate"


def _wheel_fixture() -> tuple[str, bytes]:
	return "quality_gate-2.0.0-py3-none-any.whl", b"policy-wheel-fixture"


def _archive(
	path: Path,
	wheel_name: str,
	wheel: bytes,
	*,
	manifest_version: str = RELEASE,
	tool_path: str = "gitleaks",
	unsafe_member: bool = False,
	invalid_file_entry: bool = False,
) -> None:
	tool = b"scanner"
	file_inventory = (
		'files = ["invalid"]'
		if invalid_file_entry
		else f'''[[release.files]]
path = "{wheel_name}"
sha256 = "{hashlib.sha256(wheel).hexdigest()}"'''
	)
	release_manifest = f'''[release]
version = "{manifest_version}"

{file_inventory}

[[release.tools]]
name = "gitleaks"
version = "8.30.1"
path = "{tool_path}"
sha256 = "{hashlib.sha256(tool).hexdigest()}"
'''
	with zipfile.ZipFile(path, "w") as archive:
		archive.writestr("release.toml", release_manifest)
		archive.writestr("quality_gate/policy/", b"")
		archive.writestr(wheel_name, wheel)
		archive.writestr("gitleaks", tool)
		if unsafe_member:
			archive.writestr("../escaped.txt", b"unsafe")


def _metadata(archive: Path, *, release: str = RELEASE, asset: str = ASSET) -> dict[str, object]:
	return {
		"tag_name": release,
		"immutable": True,
		"assets": [
			{
				"name": asset,
				"browser_download_url": (
					f"https://github.com/{REPOSITORY}/releases/download/{release}/{asset}"
				),
				"digest": f"sha256:{hashlib.sha256(archive.read_bytes()).hexdigest()}",
			}
		],
	}


def _write_metadata(path: Path, value: dict[str, object]) -> None:
	path.write_text(json.dumps(value), encoding="utf-8")


def _unified_archive(
	path: Path, *, extra_member: bool = False, compression: int = zipfile.ZIP_STORED
) -> None:
	version = "v2.0.6"
	files = [
		("quality_gate-2.0.6-py3-none-any.whl", "artifact"),
		*(
			(f"{name}-{dependency_version}-py3-none-any.whl", "dependency")
			for name, dependency_version in release_dependencies(version.removeprefix("v")).items()
		),
		*((policy_path, "policy") for policy_path in UNIFIED_RELEASE_POLICY_FILES),
	]
	tools = []
	for name, tool_version in release_tools(version.removeprefix("v")).items():
		tool_path = (
			f"{name}-{tool_version}-py3-none-any.whl"
			if name not in {"gitleaks", "biome"}
			else {"gitleaks": "gitleaks", "biome": "biome-linux-x64"}[name]
		)
		tools.append((name, tool_version, tool_path))
	payloads = {file_path: f"payload:{file_path}".encode() for file_path, _kind in files}
	payloads.update({path: f"tool:{name}".encode() for name, _version, path in tools})
	manifest = ["[release]", f'version = "{version}"', ""]
	for file_path, kind in files:
		manifest.extend(
			[
				"[[release.files]]",
				f'path = "{file_path}"',
				f'sha256 = "{hashlib.sha256(payloads[file_path]).hexdigest()}"',
				f'kind = "{kind}"',
				"",
			]
		)
	for name, tool_version, tool_path in tools:
		manifest.extend(
			[
				"[[release.tools]]",
				f'name = "{name}"',
				f'version = "{tool_version}"',
				f'path = "{tool_path}"',
				f'sha256 = "{hashlib.sha256(payloads[tool_path]).hexdigest()}"',
				"",
			]
		)
	with zipfile.ZipFile(path, "w", compression=compression) as archive:
		archive.writestr("release.toml", "\n".join(manifest))
		for member_path, content in payloads.items():
			archive.writestr(member_path, content)
		if extra_member:
			archive.writestr("unexpected.txt", b"unexpected")


def _mismatch_unified_member_checksum(path: Path, member_path: str) -> None:
	with zipfile.ZipFile(path) as archive:
		members = [(member.filename, archive.read(member)) for member in archive.infolist()]
	assert any(name == member_path for name, _content in members)
	with zipfile.ZipFile(path, "w") as archive:
		for name, content in members:
			archive.writestr(
				name,
				b"member content changed without updating release.toml"
				if name == member_path
				else content,
			)


def test_ci_rejects_a_foreign_archive_even_with_a_matching_digest(tmp_path: Path) -> None:
	archive = tmp_path / "quality-gate-v2.0.0-Windows.zip"
	metadata = tmp_path / "release.json"
	_archive(archive, *_wheel_fixture())
	_write_metadata(metadata, _metadata(archive, asset=archive.name))
	with pytest.raises(ci_release.CiReleaseError, match="Linux"):
		ci_release.verify_release_asset(
			metadata,
			archive,
			tmp_path / "verified",
			expected_release=RELEASE,
			expected_name=archive.name,
		)


def test_ci_release_verifier_accepts_an_exact_unified_inventory(tmp_path: Path) -> None:
	archive = tmp_path / "quality-gate-v2.0.6-Linux.zip"
	metadata = tmp_path / "release.json"
	target = tmp_path / "verified"
	_unified_archive(archive)
	asset = archive.name
	_write_metadata(metadata, _metadata(archive, release="v2.0.6", asset=asset))

	wheel = ci_release.verify_release_asset(
		metadata,
		archive,
		target,
		expected_release="v2.0.6",
		expected_name=asset,
	)

	assert wheel == target / "quality_gate-2.0.6-py3-none-any.whl"


@pytest.mark.parametrize(
	("member_path", "diagnostic"),
	[
		("quality_gate-2.0.6-py3-none-any.whl", "release wheel checksum mismatch"),
		(
			"quality_gate/policy/ruff.toml",
			"release file checksum mismatch: quality_gate/policy/ruff.toml",
		),
		("gitleaks", "release file checksum mismatch: gitleaks"),
	],
	ids=["wheel", "policy-file", "native-tool"],
)
@pytest.mark.parametrize("existing_target", [False, True], ids=["new-target", "existing-target"])
def test_ci_release_verifier_rejects_member_checksum_mismatch_before_extraction(
	member_path: str,
	diagnostic: str,
	existing_target: bool,
	tmp_path: Path,
) -> None:
	archive = tmp_path / "quality-gate-v2.0.6-Linux.zip"
	metadata = tmp_path / "release.json"
	target = tmp_path / "member-mismatch"
	_unified_archive(archive)
	_mismatch_unified_member_checksum(archive, member_path)
	_write_metadata(metadata, _metadata(archive, release="v2.0.6", asset=archive.name))
	sentinel = target / "preserved.txt"
	if existing_target:
		target.mkdir()
		sentinel.write_bytes(b"preserve existing contents")

	with pytest.raises(ci_release.CiReleaseError) as error:
		ci_release.verify_release_asset(
			metadata,
			archive,
			target,
			expected_release="v2.0.6",
			expected_name=archive.name,
		)

	assert str(error.value) == diagnostic
	if existing_target:
		assert list(target.iterdir()) == [sentinel]
		assert sentinel.read_bytes() == b"preserve existing contents"
	else:
		assert not target.exists()


@pytest.mark.parametrize("limited_resource", ["entries", "size"])
def test_ci_release_verifier_accepts_archive_at_resource_bound(
	limited_resource: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	archive = tmp_path / "quality-gate-v2.0.6-Linux.zip"
	metadata = tmp_path / "release.json"
	target = tmp_path / "at-bound"
	_unified_archive(archive, compression=zipfile.ZIP_DEFLATED)
	_write_metadata(metadata, _metadata(archive, release="v2.0.6", asset=archive.name))
	with zipfile.ZipFile(archive) as release_archive:
		members = release_archive.infolist()
	entry_count = len(members)
	expanded_size = sum(member.file_size for member in members)
	assert sum(member.compress_size for member in members) < expanded_size
	entry_limit = entry_count if limited_resource == "entries" else entry_count + 1
	size_limit = expanded_size if limited_resource == "size" else expanded_size + 1
	monkeypatch.setattr(ci_release, "MAX_ARCHIVE_ENTRIES", entry_limit)
	monkeypatch.setattr(ci_release, "MAX_ARCHIVE_BYTES", size_limit)

	wheel = ci_release.verify_release_asset(
		metadata,
		archive,
		target,
		expected_release="v2.0.6",
		expected_name=archive.name,
	)

	assert wheel == target / "quality_gate-2.0.6-py3-none-any.whl"
	assert wheel.read_bytes() == b"payload:quality_gate-2.0.6-py3-none-any.whl"
	assert (target / "gitleaks").read_bytes() == b"tool:gitleaks"


@pytest.mark.parametrize("limited_resource", ["entries", "size"])
@pytest.mark.parametrize("existing_target", [False, True], ids=["absent", "existing"])
def test_ci_release_verifier_rejects_archive_one_over_resource_bound(
	limited_resource: str,
	existing_target: bool,
	tmp_path: Path,
	monkeypatch: pytest.MonkeyPatch,
) -> None:
	archive = tmp_path / "quality-gate-v2.0.6-Linux.zip"
	metadata = tmp_path / "release.json"
	target = tmp_path / "over-bound"
	_unified_archive(archive, compression=zipfile.ZIP_DEFLATED)
	_write_metadata(metadata, _metadata(archive, release="v2.0.6", asset=archive.name))
	with zipfile.ZipFile(archive) as release_archive:
		members = release_archive.infolist()
	entry_count = len(members)
	expanded_size = sum(member.file_size for member in members)
	entry_limit = entry_count - 1 if limited_resource == "entries" else entry_count + 1
	size_limit = expanded_size - 1 if limited_resource == "size" else expanded_size + 1
	monkeypatch.setattr(ci_release, "MAX_ARCHIVE_ENTRIES", entry_limit)
	monkeypatch.setattr(ci_release, "MAX_ARCHIVE_BYTES", size_limit)
	sentinel = target / "preserved.txt"
	if existing_target:
		target.mkdir()
		sentinel.write_bytes(b"preserve existing contents")

	limit = "entry" if limited_resource == "entries" else "size"
	with pytest.raises(
		ci_release.CiReleaseError, match=f"^release archive exceeds the {limit} limit$"
	):
		ci_release.verify_release_asset(
			metadata,
			archive,
			target,
			expected_release="v2.0.6",
			expected_name=archive.name,
		)

	if existing_target:
		assert list(target.iterdir()) == [sentinel]
		assert sentinel.read_bytes() == b"preserve existing contents"
	else:
		assert not target.exists()


def test_ci_release_verifier_rejects_an_unexpected_unified_file(tmp_path: Path) -> None:
	archive = tmp_path / "quality-gate-v2.0.6-Linux.zip"
	metadata = tmp_path / "release.json"
	target = tmp_path / "unexpected"
	_unified_archive(archive, extra_member=True)
	asset = archive.name
	_write_metadata(metadata, _metadata(archive, release="v2.0.6", asset=asset))

	result = ci_release.main(
		[
			"--metadata",
			str(metadata),
			"--archive",
			str(archive),
			"--target",
			str(target),
			"--release",
			"v2.0.6",
			"--asset-name",
			asset,
		]
	)

	assert result == runner_domain.EXIT_UNCHECKED
	assert not target.exists()


def test_ci_release_verifier_extracts_only_a_trusted_immutable_asset(tmp_path: Path) -> None:
	"""Verify a matching GitHub digest authorizes extraction of the release."""

	archive = tmp_path / ASSET
	metadata = tmp_path / "release.json"
	target = tmp_path / "verified"
	wheel_name, wheel_content = _wheel_fixture()
	_archive(archive, wheel_name, wheel_content)
	_write_metadata(metadata, _metadata(archive))

	wheel = ci_release.verify_release_asset(
		metadata,
		archive,
		target,
		expected_release=RELEASE,
		expected_name=ASSET,
	)

	assert wheel == target / wheel_name
	assert wheel.read_bytes() == wheel_content
	assert (target / "gitleaks").read_bytes() == b"scanner"


def test_ci_release_verifier_rejects_an_incomplete_unified_inventory(tmp_path: Path) -> None:
	"""The unified release cannot fall back to the historical minimal inventory."""

	archive = tmp_path / "quality-gate-v2.0.6-Linux.zip"
	metadata = tmp_path / "release.json"
	target = tmp_path / "incomplete"
	wheel_name, wheel_content = _wheel_fixture()
	_archive(archive, wheel_name, wheel_content, manifest_version="v2.0.6")
	asset = archive.name
	_write_metadata(metadata, _metadata(archive, release="v2.0.6", asset=asset))

	result = ci_release.main(
		[
			"--metadata",
			str(metadata),
			"--archive",
			str(archive),
			"--target",
			str(target),
			"--release",
			"v2.0.6",
			"--asset-name",
			asset,
		]
	)

	assert result == runner_domain.EXIT_UNCHECKED
	assert not target.exists()


def _mutable(value: dict[str, object]) -> None:
	value["immutable"] = False


def _missing_digest(value: dict[str, object]) -> None:
	assets = value["assets"]
	assert isinstance(assets, list)
	asset = assets[0]
	assert isinstance(asset, dict)
	asset.pop("digest")


def _mismatched_digest(value: dict[str, object]) -> None:
	assets = value["assets"]
	assert isinstance(assets, list)
	asset = assets[0]
	assert isinstance(asset, dict)
	asset["digest"] = f"sha256:{'0' * 64}"


@pytest.mark.parametrize("mutate", [_mutable, _missing_digest, _mismatched_digest])
def test_ci_release_verifier_rejects_untrusted_metadata_before_extraction(
	mutate: Callable[[dict[str, object]], None],
	tmp_path: Path,
	capsys: pytest.CaptureFixture[str],
) -> None:
	"""Verify mutable or mismatched GitHub metadata fails closed before extraction."""

	archive = tmp_path / ASSET
	metadata = tmp_path / "release.json"
	target = tmp_path / "untrusted"
	wheel_name, wheel_content = _wheel_fixture()
	_archive(archive, wheel_name, wheel_content)
	value = _metadata(archive)
	mutate(value)
	_write_metadata(metadata, value)

	result = ci_release.main(
		[
			"--metadata",
			str(metadata),
			"--archive",
			str(archive),
			"--target",
			str(target),
			"--release",
			RELEASE,
			"--asset-name",
			ASSET,
		]
	)

	assert result == runner_domain.EXIT_UNCHECKED
	assert "unchecked" in capsys.readouterr().err
	assert not target.exists()


def test_ci_release_verifier_rejects_manifest_version_before_extraction(tmp_path: Path) -> None:
	archive = tmp_path / ASSET
	metadata = tmp_path / "release.json"
	target = tmp_path / "wrong-version"
	wheel_name, wheel_content = _wheel_fixture()
	_archive(archive, wheel_name, wheel_content, manifest_version="v9.9.9")
	_write_metadata(metadata, _metadata(archive))

	result = ci_release.main(
		[
			"--metadata",
			str(metadata),
			"--archive",
			str(archive),
			"--target",
			str(target),
			"--release",
			RELEASE,
			"--asset-name",
			ASSET,
		]
	)

	assert result == runner_domain.EXIT_UNCHECKED
	assert not target.exists()


def test_ci_release_verifier_rejects_unsafe_archive_member_before_extraction(
	tmp_path: Path,
) -> None:
	archive = tmp_path / ASSET
	metadata = tmp_path / "release.json"
	target = tmp_path / "unsafe-member"
	wheel_name, wheel_content = _wheel_fixture()
	_archive(archive, wheel_name, wheel_content, unsafe_member=True)
	_write_metadata(metadata, _metadata(archive))

	result = ci_release.main(
		[
			"--metadata",
			str(metadata),
			"--archive",
			str(archive),
			"--target",
			str(target),
			"--release",
			RELEASE,
			"--asset-name",
			ASSET,
		]
	)

	assert result == runner_domain.EXIT_UNCHECKED
	assert not target.exists()


def test_ci_release_verifier_rejects_unsafe_tool_path_without_chmod_outside_target(
	tmp_path: Path,
) -> None:
	archive = tmp_path / ASSET
	metadata = tmp_path / "release.json"
	target = tmp_path / "unsafe-tool"
	external = tmp_path / "external-tool"
	external.write_bytes(b"must not be changed")
	initial_mode = external.stat().st_mode
	wheel_name, wheel_content = _wheel_fixture()
	_archive(archive, wheel_name, wheel_content, tool_path="../external-tool")
	_write_metadata(metadata, _metadata(archive))

	result = ci_release.main(
		[
			"--metadata",
			str(metadata),
			"--archive",
			str(archive),
			"--target",
			str(target),
			"--release",
			RELEASE,
			"--asset-name",
			ASSET,
		]
	)

	assert result == runner_domain.EXIT_UNCHECKED
	assert external.stat().st_mode == initial_mode


def test_ci_release_verifier_rejects_invalid_manifest_entries_before_extraction(
	tmp_path: Path,
) -> None:
	archive = tmp_path / ASSET
	metadata = tmp_path / "release.json"
	target = tmp_path / "invalid-manifest"
	wheel_name, wheel_content = _wheel_fixture()
	_archive(archive, wheel_name, wheel_content, invalid_file_entry=True)
	_write_metadata(metadata, _metadata(archive))

	result = ci_release.main(
		[
			"--metadata",
			str(metadata),
			"--archive",
			str(archive),
			"--target",
			str(target),
			"--release",
			RELEASE,
			"--asset-name",
			ASSET,
		]
	)

	assert result == runner_domain.EXIT_UNCHECKED
	assert not target.exists()
