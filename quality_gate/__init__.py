"""Shared local and CI quality gate."""

from . import _host as _host
from .checks.secrets import secret_audit_result, secret_candidate_result, secret_history_result
from .core.contracts import (
	CheckResult,
	Finding,
	Manifest,
	Status,
	SupplementalTest,
	ValidationError,
	Verdict,
	Waiver,
	WebComponent,
	fingerprint_secret,
	load_manifest,
	redact,
)
from .environments.distribution import DistributionError, PolicyCache, ReleaseManifest
from .environments.runtime import (
	RuntimeInspection,
	RuntimeManager,
	RuntimeUnavailable,
	runtime_fingerprint,
)

__version__ = "5.2.0"

__all__ = [
	"CheckResult",
	"Finding",
	"Manifest",
	"Status",
	"SupplementalTest",
	"ValidationError",
	"Verdict",
	"Waiver",
	"WebComponent",
	"fingerprint_secret",
	"load_manifest",
	"redact",
	"DistributionError",
	"PolicyCache",
	"ReleaseManifest",
	"RuntimeInspection",
	"RuntimeManager",
	"RuntimeUnavailable",
	"runtime_fingerprint",
	"secret_audit_result",
	"secret_candidate_result",
	"secret_history_result",
]
