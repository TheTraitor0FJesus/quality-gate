# Connect a consumer repository

Use this guide to add Quality Gate to a repository or update an existing consumer. The manifest
template and reusable workflow template hold the setup shape; code and workflows remain the source
of truth for command behavior.

## Add Quality Gate

1. Copy [the manifest template](../templates/quality-gate.toml) to `quality-gate.toml`. Replace
   `REVIEW_REQUIRED`, declare the repository's applicable domains and required documents, and add
   each Python component with its dependencies, test paths, and explicit test applicability.
2. Copy [the workflow template](../templates/quality.yml) into `.github/workflows/quality.yml`.
   Replace its placeholder with the full 40-character commit SHA for the reusable workflow. Keep
   the workflow permissions read-only unless the consumer has a separately justified need.
3. Prepare and check the consumer from its repository root:

   ```text
   quality-gate --root <consumer> validate
   quality-gate sync --source <release-archive> --version <policy-release>
   quality-gate --root <consumer> setup
   quality-gate --root <consumer> doctor
   ```

   `sync --url` is also available when downloading a release is intended. Network use belongs to
   this explicit sync step. Use a published immutable policy release; the selected policy release
   and Quality Gate workflow SHA must form a compatible pair.
4. Review the first pull request's Quality Gate result and set the repository's merge protections
   according to the hosting plan. For a private GitHub Free consumer, the workflow reports that
   default-branch push detection is not server-side enforcement. Review Actions results manually
   before merging a pull request.

## Update or roll back a consumer

A consumer has two independent pins. `quality.policy_release` in `quality-gate.toml` selects its
immutable policy and tools. Each reusable Quality Gate workflow call uses a full provider commit
SHA that selects the workflow implementation. Update the policy release and every active Quality
Gate workflow SHA together in one reviewed consumer change. A policy change alone does not update
the CI workflow, and a workflow change alone does not select a new policy.

After a published release, the consumer rollout workflow can open or refresh a pull request for
registered consumers. An existing managed PR retains its number and branch when refreshed to the
newest release. Rollout normalizes managed settings in the common ancestor, current default branch
and PR head before merging user changes. It publishes a merge commit without force-push or a
GitHub merge of the old pins. Consumer history is normalized one managed file at a time: an absent
or incompatible historical file remains raw without blocking normalization of the other files.
Current branches and the merged result must pass the complete migration. Unrelated files and file modes
are preserved. Conflicting user
changes stop the update with the affected path before changing the branch. Resolve those changes
in the existing PR and retry rollout. Branch movement during planning requires a fresh retry.
Review the complete diff and checks, then merge it as a human-reviewed change.
If rollout automation missed the release, the provider's `consumer-release-rollout.yml` can be run
with the published version and verified helper SHA. See [rollout behavior](../.github/workflows/consumer-release-rollout.yml)
and [the consumer registry](../.github/quality-gate-consumers.json) for the configured targets.

To roll back, restore both pins to the last known-good policy and Quality Gate workflow SHA in a
new consumer change. Run `validate`, `setup`, and `doctor`, then verify the resulting CI candidate.
The local `sync --rollback` command changes cache selection only; it does not change either
repository pin.

## Adopt the v5 testing split

Update the policy and workflow pins together to the published v5 pair. The new reusable workflow
rejects a pre-v5 consumer engine. Published older workflow/policy pairs retain their behavior.
For callers that already handle PRs, keep the caller's `pull_request` trigger reachable for
`opened`, `synchronize`, `reopened` and `edited`, including PR retargets. Without `types`, GitHub uses only opened, synchronize and reopened.
The rollout adds the required activity list or extends an existing activity list only for an
existing `pull_request` event. Deployment callers using `push` and `workflow_dispatch` keep their
events and filters; rollout never adds a PR trigger. Unsupported caller
syntax stops rollout for an explicit repair instead of silently omitting retarget checks.

For the v5.0.1 repair, grant `contents: read` and `pull-requests: read` in the caller's
top-level permissions. If the Quality Gate calling job has its own permissions mapping, grant
both there too. No write permission is needed. The rollout parses the complete document as
YAML 1.2, updates existing permission mappings regardless of key order or indentation,
and preserves unrelated settings and comments.
Every workflow and registered template is parsed before selecting callers from `jobs.*.uses`;
quoted keys and flow mappings use the same discovery and migration path. An unclassifiable
document stops the consumer update before any GitHub writes or policy pin changes.
Duplicate keys, anchors, aliases, merge keys, explicit tags and conflicting grants stop rollout
before GitHub writes. The serialized result must preserve all fields outside the migration
allowlist and remain unchanged on a second migration. Integrity uses the same strict parser
for caller permission validation and rejects layouts its bounded workflow analysis cannot read.
Rollout also applies that integrity layout check to the serialized v5 caller before publishing.
Flow-style caller jobs, `on`, `push` and `concurrency` mappings require a manual conversion
to block mappings; rollout rejects them before writes rather than publishing an incompatible caller.
It updates registered additional templates too, including `skills/setup-repo/assets/quality-workflow.yml`.

After v5.0.1 is published and its release record is verified, set `quality.policy_release` to
`v5.0.1` and every Quality Gate workflow reference to that release's full provider commit SHA in
one consumer PR. Keep existing runner selection, inputs, filters and PR activities. Verify both
execution jobs and the aggregate on the current default-target PR, including metadata access
with the built-in token for a private consumer. Publication alone does not establish that result.
For rollback, restore the previous policy/workflow pair together in a new change. The added read
permission can remain for older workflows. The v5.0.0 pair retains the incident's known defects;
choose the last qualified pair when restoring service. Local cache rollback does not change CI.

The shared workflow runs separate `Quality checks` and `Full pytest` jobs with independent setup.
The existing required `Quality Gate` aggregate includes full pytest for PRs targeting the default
branch. Keep that aggregate required with strict up-to-date protection where available. On hosts
without enforcement, review both execution results and current base/head identity before merging.
See [independent testing](testing.md) for events, evidence and failure behavior. No per-consumer
pytest workflow or test-path list is needed. Preserve any required runner selection, including
Windows for the skills repository.

## Migrate a schema 1 manifest

`quality-gate migrate` prints a schema 2 proposal without editing files. Review the proposal and
apply the intended changes to `quality-gate.toml` yourself. Then run `validate`, `setup`, and
`doctor` for the consumer. Run `audit` only when the task or applicable instructions separately
require it.

## Local tools and CI pins

`quality-gate version` reports the installed engine package version. The consumer manifest selects
the policy release, and each workflow call selects the CI implementation by its full commit SHA.
Updating a machine's local CLI installation or policy cache does not update either repository pin.
Keep local tool maintenance separate from consumer rollout changes.

For command meanings and recovery, see [Operations](operations.md). For Quality Gate's own product
release procedure, see [Release procedure](release.md).
