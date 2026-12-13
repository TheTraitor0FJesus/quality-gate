# Python package reference

The package root exports the names listed in [__all__](../quality_gate/__init__.py).
The console interfaces are the normal consumer entry points. Python callers must
supply the same validated inputs and prepared prerequisites; importing a helper
does not provision a release or authorize publication. See [concepts](concepts.md).

## Result and manifest models

The following immutable data models are defined by
[contract_models.py](../quality_gate/contract_models.py). Constructors accept the
named fields below. The source defines optional telemetry fields and validation.
Use [load_manifest](#load_manifest) to validate a manifest instead of constructing
one from untrusted input.

| Export | Constructor inputs and meaning |
| --- | --- |
| `CheckResult` | `check_id`, `status`, `summary`, `findings=()`, `recovery_action=None`, `waiver_target=None`; status constraints below; one check outcome |
| `Finding` | Optional `path`, `line`, `message`, `action`; one attributed diagnostic |
| `Manifest` | Policy release, repository contract, Python/web components, supplemental tests, waivers and optional exclusions |
| `Status` | String enum with passed, failed, unchecked, not_applicable and waived values |
| `SupplementalTest` | `name`, `runner`, `targets`; a validated external test declaration |
| `Verdict` | `results`, optional operation telemetry and admission wait; aggregate with blocking exit precedence |
| `Waiver` | Kind, check ID, exact target, reason, approver, review/expiry dates and required `fingerprint: str | None`, with no default |
| `WebComponent` | Name, root, JavaScript/CSS patterns, exclusions and four size limits |

### CheckResult constraints

`CheckResult(check_id, status, summary, findings=(), recovery_action=None,
waiver_target=None, _secrets=(), omitted_findings=0, telemetry=None,
profile_details=(), profile_outcome=None)` raises `ValueError` when:

- `check_id` does not match `^[a-z][a-z0-9_.-]{1,63}$`, or `summary` is blank.
- `omitted_findings` is neither `None` nor a nonnegative integer. Booleans are rejected.
- `status` is `FAILED`, `UNCHECKED` or `NOT_APPLICABLE` and `recovery_action` is empty.
- `status` is `WAIVED` and `waiver_target` is blank or contains `*`, `?`, `[`, `]`, `{` or `}`.
- `status` is `PASSED` and `findings` is nonempty or `omitted_findings` is not zero.

A parameter with a default can therefore still be required for a particular status.
`telemetry` is a `StageTiming` or `None`; `_secrets` supplies redaction values.
`profile_details` and `profile_outcome` carry optional profiling data.
`Verdict` rejects duplicate check IDs and invalid `admission_wait_ms`, which must be
`None` or a nonnegative integer, excluding booleans. Its exit code is 2 for unchecked
results or incomplete operation telemetry, otherwise 1 for failed results, otherwise 0.
All `Waiver` fields are required arguments, including `fingerprint=None` for a waiver
without a secret fingerprint. `Manifest.python_scope_exclusions` defaults to `()`;
all other `Manifest` fields and every `WebComponent` and `SupplementalTest` field
are required. `Finding` defaults are `path=""`, `line=None`, `message=""`, `action=""`.

See the [manifest reference](manifest.md) for declaration fields and
[verification meaning](concepts.md#readiness-and-verification) for result semantics.

## load_manifest

`load_manifest(root=".", manifest_name="quality-gate.toml") -> Manifest` reads and
validates TOML relative to the supplied root. It raises `ValidationError` for a
contract failure. The [validator](../quality_gate/contracts.py) owns policy gates
and input bounds.

## ValidationError

`ValidationError(path, message)` identifies a rejected contract field. It does not
represent a successful partial manifest. Correct the declaration and validate again.

## fingerprint_secret

`fingerprint_secret(value: str) -> str` returns the SHA-256 identity used for an
exact secret waiver. Do not substitute a redacted placeholder for the actual value.
See [fingerprint compatibility](edit-secrets.md#fingerprint-correction-and-release-boundary).

## redact

`redact(text: str, secrets=()) -> str` redacts known values and sensitive output
patterns. It returns text; it does not authorize exposing raw tool output. The
implementation belongs to [output_redaction.py](../quality_gate/output_redaction.py).

## PolicyCache

`PolicyCache(root=None)` selects a cache root. Its sync, select, verify, rollback and
prune operations manage immutable release inventory. Mutation is explicit; inspection
must not be treated as provisioning. See [distribution.py](../quality_gate/distribution.py)
for method signatures and [sync](cli.md#sync) for the public operational route.

## ReleaseManifest

`ReleaseManifest(version, files, tools)` is the immutable release inventory returned
by distribution operations. Version and verified digests bind artifacts; a constructed
record alone does not prove a verified release.

## DistributionError

`DistributionError` reports invalid, missing or inconsistent release/cache data.
Restore the exact artifact through explicit sync rather than accepting partial data.

## RuntimeManager

`RuntimeManager(cache=None)` inspects or prepares component environments using a
policy cache. Inspection and creation are separate operations. See
[runtime.py](../quality_gate/runtime.py) for method inputs and [runtime inventory](runtimes.md)
for read-only readiness semantics.

## RuntimeInspection

`RuntimeInspection(path, python, current, reason=None, contents=None)` carries runtime location,
optional executable, readiness and an unavailable reason. The optional contents digest lets callers
recheck installation integrity with `intact()`. Readiness does not establish that tests passed.

## RuntimeUnavailable

`RuntimeUnavailable` reports missing or unusable runtime prerequisites. It blocks
verification; use explicit setup or repair before retrying.

## runtime_fingerprint

`runtime_fingerprint(identity: RuntimeIdentity) -> str` returns the deterministic
component verification fingerprint. Supply a validated identity produced by the runtime module.
Different fingerprints can refer to one prepared environment. Use `RuntimeManager.path_for` to
locate it.

## Lesson

`Lesson(id, status, incident, expected_layer, miss_cause, adaptation, evidence, path)`
is one parsed incident. Its completion property requires adaptation and evidence.
The status label alone does not establish completion. See [lesson format](lessons.md).

## LessonError

`LessonError(message, *, path=None)` identifies malformed or unreadable lesson input.
A malformed collection cannot establish readiness.

## load_lessons

`load_lessons(root=".") -> tuple[Lesson, ...]` reads bounded incident Markdown files
and rejects malformed or duplicate records. An absent directory returns no lessons.
See [lessons.py](../quality_gate/lessons.py).

## lessons_result

`lessons_result(root=".", *, is_complete_required=False, check_id="lessons.learning")`
returns a `CheckResult`. Ordinary checks retain open records; audit requires completion.

## release_readiness

`release_readiness(root=".") -> CheckResult` requires complete, readable lessons under
the release check ID. It does not run other release obligations.

## ensure_release_ready

`ensure_release_ready(root=".") -> None` raises `ReleaseBlocked` when lesson readiness
fails. Consumer policy sync deliberately does not invoke this release controller.

## ReleaseBlocked

`ReleaseBlocked` reports a lesson-readiness failure. Passing this one boundary does
not authorize publication. See the [release procedure](release.md).

## secret_candidate_result

`secret_candidate_result(root, manifest, prepared) -> CheckResult` scans materialized
candidate content with a `PreparedScanner`. It requires validated inputs and does
not prepare the scanner. See [secrets.py](../quality_gate/secrets.py).

## secret_history_result

`secret_history_result(repository, manifest, prepared, *, base=None, head="HEAD")`
returns a `CheckResult` for the selected history range. Missing or incomplete history
cannot establish a clean result. Secret waivers bind exact location and fingerprint.

## secret_audit_result

`secret_audit_result(repository, manifest, prepared) -> CheckResult` scans full reachable
history using the prepared scanner. Scanner diagnostics must retain the existing
redaction boundary; see [secret interface](edit-secrets.md) for related semantics.
