"""Cross-run preparation inputs are data, never verification evidence."""

import hashlib
import zipfile
from pathlib import Path

import pytest

from quality_gate import ci_preparation


def test_key_partitions_only_material_inputs() -> None:
	key = ci_preparation.cache_key
	assert key("release", b"lock") != key("other", b"lock")
	assert key("release", b"lock") != key("release", b"changed")
	assert key("release", b"lock") != key("release", None)


@pytest.mark.parametrize("damage", ["missing", "truncated", "wrong", "extra", "backend", "none"])
def test_restore_requires_complete_verified_inputs(tmp_path: Path, damage: str) -> None:
	payload = tmp_path / "payload.zip"
	archive = b"immutable policy"
	wheel = b"backend"
	lock = f"setuptools==1 --hash=sha256:{hashlib.sha256(wheel).hexdigest()}".encode()
	with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED) as bundle:
		if damage != "missing":
			bundle.writestr("policy.zip", b"other" if damage == "wrong" else archive)
		if damage == "extra":
			bundle.writestr("../escaped", b"unexpected")
		bundle.writestr("setuptools-1-py3-none-any.whl", b"bad" if damage == "backend" else wheel)
	if damage == "truncated":
		payload.write_bytes(payload.read_bytes()[:-10])
	target = tmp_path / "inputs"
	hit = ci_preparation.restore(payload, target, hashlib.sha256(archive).hexdigest(), lock)
	assert hit == (damage == "none")
	assert not (tmp_path / "escaped").exists()
	if hit:
		assert (target / "policy.zip").read_bytes() == archive
		assert (target / "setuptools-1-py3-none-any.whl").read_bytes() == wheel
	else:
		assert not target.exists()


def test_restore_never_replaces_existing_state(tmp_path: Path) -> None:
	payload = tmp_path / "payload.zip"
	with zipfile.ZipFile(payload, "w") as bundle:
		bundle.writestr("policy.zip", b"verified")
	target = tmp_path / "inputs"
	target.symlink_to(tmp_path, target_is_directory=True)
	assert not ci_preparation.restore(
		payload, target, hashlib.sha256(b"verified").hexdigest(), None
	)
	assert not (tmp_path / "policy.zip").exists()


def test_publish_verified_inputs_before_candidate_setup() -> None:
	from ruamel.yaml import YAML

	action = Path(__file__).resolve().parents[1] / ".github/actions/prepare/action.yml"
	steps = YAML(typ="safe").load(action.read_text(encoding="utf-8"))["runs"]["steps"]
	(publish,) = [step for step in steps if "upload-artifact@" in step.get("uses", "")]
	assert publish["continue-on-error"]
	assert "quality-checks" in publish["if"]
	assert "miss" in publish["if"]
	assert publish["with"]["path"] == "${{ steps.policy_release.outputs.inputs }}"
	before = "\n".join(step.get("run", "") for step in steps[: steps.index(publish)])
	assert before.index("ci_preparation.py") < before.index("ci_release.py")
	assert "bootstrap-setup" not in before
