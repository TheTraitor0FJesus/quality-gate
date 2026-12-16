"""Read bounded, untrusted Actions artifacts into a fresh private job directory."""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import sys
import zipfile
import zlib
from pathlib import Path

if __package__ in {None, ""}:
	sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
	__package__ = "quality_gate"

from .ci_release import MAX_ARCHIVE_BYTES, _trusted_asset_digest

MAX_BACKEND = 8 * 1024 * 1024


def cache_key(identity: str, lock: bytes | None) -> str:
	"""Partition by the immutable inventory and only the extra packages being cached."""
	inputs = (
		identity,
		platform.system(),
		platform.machine(),
		sys.implementation.name,
		sys.version,
		None if lock is None else hashlib.sha256(lock).hexdigest(),
	)
	return "qg-inputs-v1-" + hashlib.sha256(repr(inputs).encode()).hexdigest()


def _backend(bundle: zipfile.ZipFile, lock: bytes) -> dict[str, bytes]:
	names = [name for name in bundle.namelist() if name != "policy.zip"]
	if len(names) != 1 or not re.fullmatch(r"setuptools-[0-9.]+-py3-none-any\.whl", names[0]):
		return {}
	name = names[0]
	if bundle.getinfo(name).file_size > MAX_BACKEND:
		return {}
	data = bundle.read(name)
	hashes = re.findall(rb"--hash=sha256:([a-f0-9]{64})\b", lock)
	if hashlib.sha256(data).hexdigest().encode() not in hashes:
		return {}
	return {name: data}


def restore(payload: Path, target: Path, digest: str, lock: bytes | None) -> bool:
	"""Accept only complete inputs matching independent pins, never extract arbitrary paths."""
	try:
		with zipfile.ZipFile(payload) as bundle:
			if len(bundle.infolist()) != 1 + int(lock is not None) or any(
				item.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
				for item in bundle.infolist()
			):
				return False
			if bundle.getinfo("policy.zip").file_size > MAX_ARCHIVE_BYTES:
				return False
			files = {} if lock is None else _backend(bundle, lock)
			if lock is not None and not files:
				return False
			policy = bundle.read("policy.zip")
			if hashlib.sha256(policy).hexdigest() != digest:
				return False
			files["policy.zip"] = policy
		target.mkdir(mode=0o700)
		for name, content in files.items():
			with (target / name).open("xb") as stream:
				stream.write(content)
	except (OSError, KeyError, ValueError, RuntimeError, EOFError, zipfile.BadZipFile, zlib.error):
		return False
	return True


def main() -> int:
	"""Print an exact artifact name or restore a downloaded bundle."""
	repository = "TheTraitor0FJesus/quality-gate"
	metadata = json.loads(Path(os.environ["QUALITY_GATE_RELEASE_METADATA"]).read_bytes())
	release = os.environ["QUALITY_GATE_RELEASE"]
	asset = os.environ["QUALITY_GATE_ASSET_NAME"]
	digest = _trusted_asset_digest(metadata, release, asset, repository)
	lock = (
		Path(".release/build-requirements.txt").read_bytes()
		if os.environ["GITHUB_REPOSITORY"] == repository
		else None
	)
	if len(sys.argv) == 1:
		sys.stdout.write(cache_key(f"{asset}:{digest}", lock))
		return 0
	return 0 if restore(Path(sys.argv[1]), Path(sys.argv[2]), digest, lock) else 1


if __name__ == "__main__":
	raise SystemExit(main())
