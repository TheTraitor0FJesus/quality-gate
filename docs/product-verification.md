# Read-only product verification

See [concepts](concepts.md) for engine selection, candidate identity and verification evidence.

This contract identifies one pull request head and the product or service checks required for it.
It does not authorize publication. The caller owns each build or checks-only job. The shared CI
aggregate must verify the job records and uploaded evidence before it reports full-profile success.
All jobs use read-only permissions, no publication secrets and no publisher or image-writer job.
Fork PRs use the same rules. If a fork lacks a private dependency, its required result is incomplete.

## Request and result, schema 1

The request is a JSON object containing exactly `schema`, `repository`, `base_sha`, `head_sha` and
`obligations`. The repository is `owner/name`; the SHAs are full lowercase Git commit IDs. The head
is the PR head, not GitHub's synthetic merge-test commit. Each obligation has `producer`, `platform`
and `kind` (`artifact` or `checks-only`). Producer and platform are bounded flat identifiers. List
one obligation per required producer and platform, at least one and at most 64. The consumer owns
this list; a provider invocation cannot infer that an omitted platform was intended. For the
Quality Gate provider the obligation is `package/linux`, kind `artifact`; its adapter rejects
unsupported native platform requests instead of substituting Linux. Other callers continue to
declare their own producer/platform obligations.

Each `verification.json` contains `schema`, `repository`, `base_sha`, `head_sha`, `producer`,
`platform`, `kind`, `status`, `applicability`, `artifact` and `evidence`. Success requires
`status: passed` and `applicability: applicable`. An artifact result contains its flat `name`,
SHA-256 `sha256`, and exact `source_sha`. A checks-only result has `artifact: null`; it cannot
satisfy an artifact obligation. Evidence is `run/<run-id>/attempt/<attempt>`. A failed, skipped,
unsupported or missing producer does not produce a successful aggregate. Duplicate identities,
unknown fields, conflicting results and a different source or base fail closed. The result and
request JSON files are limited to 64 KiB each; there are at most 64 results, with at most one
512 MiB artifact per result.

`quality_gate.publishing.product_verification.aggregate` validates the request and result identities.
`aggregate_directory` also hashes the downloaded artifact files. Both return `content-verified`,
not a complete CI verdict. Its input is one directory per
producer, each containing only `verification.json` and, for an artifact producer, its declared
file. These functions validate content; neither authenticates the origin of its input.
`verify_transport` separately returns `transport-verified` after checking the GitHub run, latest attempt, producer job, required steps,
artifact metadata, creation time and upload-log receipt. The shared workflow must obtain these
records with its read-only Actions token, select the exact run and attempt, and reject incomplete or
ambiguous API lists. For the upload receipt, use
`GET /repos/{owner}/{repo}/actions/jobs/{job_id}/steps/{step_number}/logs` with the producer job ID and
the number of its `Upload verification evidence` step. Pass the response as `upload_log` with
`job_id`, `step_number`, and `text`. The job-wide log can contain output from PR code.
The workflow must download each artifact by its verified ID, validate GitHub's ZIP digest
before extraction, and pass only those extracted files to `aggregate_directory`. It must run both
content and transport validation on the same result records before reporting success. It must also
include the separate full audit and release-readiness obligations in the full-profile aggregate.
A caller must never substitute untrusted
JSON for GitHub API or job-log records. The proof requires job name `Verify product <producer>
<platform>`, successful `Verify product` and `Upload verification evidence` steps, and artifact
name `product-verification-<producer>-<platform>-<attempt>`. Choose producer and platform
identifiers that yield a distinct artifact name for each obligation. The upload receipt binds its
GitHub ID and ZIP SHA-256 to the upload step. The per-file digest binds the delivered product bytes. A failed
or pending newer attempt blocks a prior success; this contract does not reuse earlier attempts.

The consumer's caller schedules each required product or checks-only job on its own repository and
runs its own adapter there. Its aggregate job depends directly on all required jobs and runs even
when one fails or is skipped, so it can report an incomplete result. The shared workflow checks the
current PR base and head again before reporting success. It must not import commands from the
quality manifest or run PR product code in a privileged job. Checks-only consumers retain their
application/service checks without publishing machinery; each must name its own applicable
producer and platform and emit an explicit checks-only result. An unsupported producer remains
incomplete. Exact run and artifact evidence is not a publication receipt or authorization envelope.

## Quality Gate adapter

On the supported Linux x86-64 runner, check out `head_sha` with credentials disabled, then run
`python scripts/release_build.py --pull-request` with `SOURCE_SHA`, `BASE_SHA`, `RELEASE_PLATFORM`,
`GITHUB_REPOSITORY`, `GITHUB_RUN_ID`, `GITHUB_RUN_ATTEMPT` and `RUNNER_TEMP` set from the trusted
workflow context. The adapter checks that the checkout is clean and at the requested Git HEAD
before building, after building, and after testing. The ZIP comment records the source commit.
The PR verifier checks this comment and the archive digest against the requested build. It
builds the actual wheel and platform archive, validates the inventory and hashes, installs in an
isolated runtime, runs setup and audit, and runs the complete repository tests against the candidate
policy. On success it writes `verification.json` and the ZIP under
`$RUNNER_TEMP/quality-gate-release/<platform>/`. Upload only those two files. It does not read a
publication candidate or obtain write credentials.

The Linux run exercises the supported native binary, wheel and installation path. The isolated audit
validates the installed product; the repository suite exercises source and candidate-policy
compatibility. These checks have distinct purposes and neither replaces the other.
Release notes and required release documents remain release-readiness checks in
`verify_release_candidate`; `verify_product_candidate` omits those source preconditions. The installed
product audit scans all reachable Git history. Version and manifest consistency, archive inventory,
digests, isolated installation and audit remain product
checks. Post-merge preparation, original authorization envelope, provenance, publication permissions,
receipts and recovery remain under [the publication contract](publication.md).
