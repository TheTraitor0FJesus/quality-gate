# Shared publisher guide

See [concepts](concepts.md) for engine selection, candidate identity and verification evidence.

The provider owns reusable release workflows and their publisher. The caller owns product versions,
release notes, product configuration, builds, checks, and artifacts. Exact input/output shapes,
declaration fields, and evidence formats belong to the workflow and code that implement them.

## Release intent

The sole intent input is the transition in `.release/version.toml`. An unchanged version means
no release, including bot PRs and merges following an earlier failed publication. A normal next
major, minor or patch version relative to the published stable baseline requests publication after
an owner merge into the default branch. The predecessor version must equal that baseline.
A new bump cannot skip an unresolved earlier publication. Projections and publisher configuration
must agree with the exact source. A requested release also requires nonempty source notes.
PR titles, bodies and labels have no role in this versioned contract.

Read-only PR validation reads the exact proposed integration commit and its base, rather than a
PR head compared with today's default branch. Merged preparation uses the frozen original merge
event and proves its base on the integration graph. Merge commits must have exactly the event's
base and PR head as parents. Squash and single-commit rebase results must have that base as their
parent. A multi-commit rebase must have a linear first-parent path of the original PR commit count
to the frozen base. Missing, stale, ambiguous or larger-than-250-commit identities fail closed.
A feature-target PR and a direct push cannot authorize publication.

Prepare working-tree version metadata with the documented
[`release prepare`](cli.md#release-prepare) command, then write `.release/notes.md` separately.
Owner merge supplies authorization; local preparation grants none.
An unchanged unpublished version requires a proven retained original candidate in its ancestry.
The search skips unusable or unrelated artifacts and validates each matching candidate under its
original schema, including the original PR decision for schema 1.
Without that evidence, preparation reports an unauthorized or unresolved release state. It never
substitutes the later merge for the original failed release.

## Entry points and ownership

- `.github/workflows/release-prepare.yml` validates source version intent and retains the original
  merged candidate before product builds or release writes.
- `.github/workflows/image-writer.yml` validates a data-only image archive and pushes it to GHCR.
- `.github/workflows/release-publish.yml` checks the caller's product evidence and publishes the
  release.
- `scripts/source_release.py` starts the shared publisher from its own checkout.
- `quality_gate/publishing/publication.py` and `quality_gate/publishing/publication_flow.py` own shared version intent
  and orchestration. Product adapters do not implement another release-intent implementation or state machine.

All three reusable calls must pin the same accepted full provider commit SHA. Each wrapper checks out
the helper at GitHub's actual reusable-workflow revision and verifies that checkout before using
publication credentials. A floating caller reference or a helper checkout at a different revision
fails. The provider uses same-repository workflow references; consumers use the verified revision
from the release record.

## Caller wiring

For open-PR validation, call preparation against the default branch with read-only permissions. It
reads PR metadata and does not run product code or retain a candidate. For publication, gate
preparation on a merged PR targeting the default branch or an explicit recovery dispatch. Product
jobs run only after preparation says a build is required, and publication waits for every product job
and the image writer when configured.

The caller grants only the permissions each job needs. Product build jobs own their checks and
artifact uploads. The publisher uses the job-scoped `GITHUB_TOKEN`; its call needs `contents: write`
and read access to pull requests, Actions artifacts, and packages. Only the dedicated image-writer
job gets `packages: write`; its caller job has no extra steps. No long-lived release token or GHCR
PAT is needed. For a GHCR package owned by another repository, grant the caller under the package's
**Manage Actions access** settings.

The publisher may fail when GitHub requires `Workflows: write` to create a historical tag. The
built-in token cannot receive that permission. Keep the original candidate and follow the
[publisher recovery guide](publication-recovery.md#historical-403-requiring-workflows-write).

## Product and image boundaries

The caller declares its product version source, optional version projections, required producers,
checks, and deliverables in `.release/publisher.toml`. Use the provider's file as the Linux archive
example. The caller builds and tests the exact merged source. Product jobs upload
their declared files and evidence; the shared publisher independently verifies the producing run,
jobs, steps, artifact records, and candidate identity before publication.

For images, the shared writer loads and inspects the caller's data-only Docker archive without running
it, then pushes the configured package. Publication reads back the immutable image digest before
changing the GitHub release. An existing version tag is reusable only when a retained writer receipt
supplies the exact expected digest. If a partial push left a tag without that receipt, stop for owner
recovery. Do not infer a trusted digest from image contents, overwrite or retag the image, or delete
the tag.

## Recovery

Use [publisher recovery](publication-recovery.md) for reruns, retained candidates, and tag recovery.
The implementation is in `quality_gate/publication*.py`.

## Contract migration and consumer handoff

New preparation emits candidate schema 2 with the exact pre-merge source and version transition,
source configuration and notes, original Actions run and verified provider revision. It omits PR
prose. The delivery evidence, image-writer receipt and publication receipt retain their existing
schema 1 transport contracts, with the complete versioned candidate bound by its canonical digest.
Changing prose cannot invalidate a schema 2 candidate, its completed readback or a publisher retry.
Historical candidate schema 1 keeps its original declaration checks and receipt interpretation.
See [recovery](publication-recovery.md) before updating tooling for an in-flight release.

Adoption requires a reviewed compatible policy/workflow pair after publication. Pin preparation,
image writer and publication to the same verified provider SHA and update the read-only validation
caller too. Preserve producer names, required steps, artifact identity, permissions and deployment
verification. Remove caller-owned Release-text enforcement and body-edit jobs when adopting this
contract. No general PR-format validator is required by these release workflows. The cancelled
[PR-contract proposal](https://github.com/TheTraitor0FJesus/quality-gate/issues/223) is not an active
publication prerequisite.

The configured release-consumer audit found these adapter prerequisites. The linked source blobs
identify the audited inputs; they do not prove installed acceptance or authorize external changes.

- [ARGUS_TG adapter](https://api.github.com/repos/TheTraitor0FJesus/ARGUS_TG/git/blobs/7fd18e6d95221c36f28544890ed29f5727eae89d)
  currently requires candidate schema 1 in `_read_candidate`. Accept schema 2 before advancing its
  three v4.8.0 caller pins. Retain canonical digest, repository, PR, source and image checks, including
  the isolated Compose runtime.
- [ARGUS_WEB adapter](https://api.github.com/repos/TheTraitor0FJesus/ARGUS_WEB/git/blobs/5fc51fff4995092b5aa75c327ba8fc0b3939f11f)
  requires schema 1 in `_read_candidate`. Extend that admission for schema 2 with the existing
  canonical bytes and digest checks before changing its v4.8.0 archive callers.
- [ARGUS_tracker_multiuser adapter](https://api.github.com/repos/TheTraitor0FJesus/ARGUS_tracker_multiuser/git/blobs/3a9e0dfae9a19718424555f32ccb934a379b1840)
  consumes the canonical candidate digest through workflow outputs rather than parsing the envelope.
  Preserve its schema 1 image-writer receipt checks, deployment-source mapping and post-writer
  runtime verification when advancing its three v4.7.0 pins.

External adapters, caller pins,
repository settings and agent skills remain under their existing authorization routes. The owner
updates setup/pr skills to invoke
[`quality-gate --root <repository> release prepare patch|minor|major`](cli.md#release-prepare),
select the increment and write source notes. Skills must stop deriving publication intent from PR
prose and retain historical recovery instructions for old pins. Rollback restores the old compatible
policy/workflow pair; it does not rewrite receipts or migrate a pending candidate in place.
