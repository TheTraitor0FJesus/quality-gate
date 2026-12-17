# Connect a consumer repository

Use this guide to add Quality Gate to a repository or update an existing consumer. The manifest
template and reusable workflow template hold the setup shape; code and workflows remain the source
of truth for command behavior.

## Add Quality Gate

1. Copy [the manifest template](../templates/quality-gate.toml) to `quality-gate.toml`. Replace
   `REVIEW_REQUIRED`, declare the repository's applicable domains and required documents, and add
   each Python component with its dependencies, test paths, and explicit test applicability.
2. Copy [the workflow template](../templates/quality.yml) into `.github/workflows/quality-gate.yml`.
   Replace its placeholder with the full 40-character commit SHA for the reusable workflow. Keep
   the workflow permissions read-only unless the consumer has a separately justified need.
3. After [bootstrap](../README.md#first-check), prepare the consumer from its repository root:

   ```text
   quality-gate --root <consumer> setup
   quality-gate --root <consumer> doctor
   ```

   [Setup](cli.md#setup) can download missing prerequisites. Use an immutable release; the selected policy release
   and Quality Gate workflow SHA must form a compatible pair.
4. Complete onboarding with a successful [audit](cli.md#audit) after staging the intended
   candidate and making complete Git history available:

   ```text
   quality-gate --root <consumer> audit
   ```

   Resolve blocking findings and repeat the audit until it passes. A normal `check` without
   a base does not scan all reachable history and cannot replace this onboarding audit.
5. Review the first pull request's Quality Gate result and set the repository's merge protections
   according to the hosting plan. For a private GitHub Free consumer, the workflow reports that
   default-branch push detection is not server-side enforcement. Review Actions results manually
   before merging a pull request.

## Update or roll back a consumer

A consumer has two independent pins. `quality.policy_release` in `quality-gate.toml` selects its
immutable policy and tools. Each reusable Quality Gate workflow call uses a full provider commit
SHA that selects the workflow implementation. Update the policy release and every active Quality
Gate workflow SHA together in one reviewed consumer change. A policy change alone does not update
the CI workflow, and a workflow change alone does not select a new policy.

A provider source update or Linux-only future release does not rewrite existing consumer pins or
installed engines. An existing Windows installation continues to use its already published,
pinned version until its owner migrates it; previously published releases retain their published
behavior. New Provider releases support Linux only.
The canonical caller template has no runner override; its pinned Provider workflow selects the
supported runner. Adoption still requires a published compatible policy/workflow pair.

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
Keep the Quality Gate job reachable on default branch pushes. When using `push.branches`,
list `main` or `master` explicitly. Integrity applies literal exclusions in order but cannot
prove coverage across a later exclusion glob, even one intended for another branch.
If the default branch should still run, list it again after that pattern.

For callers that already handle PRs, keep the caller's `pull_request` trigger reachable for
`opened`, `synchronize`, `reopened` and `edited`, including PR retargets. Without `types`, GitHub uses only opened, synchronize and reopened.
The rollout adds the required activity list or extends an existing activity list only for an
existing `pull_request` event. For pairs after v5.2.0 the adaptive caller also adds `workflow_dispatch` for full verification
without replacing existing dispatch inputs. Keep the managed caller at
`.github/workflows/quality-gate.yml`; its pinned provider reference still ends in
`.github/workflows/quality.yml@<sha>`. Give the calling job `actions: read`, `contents: read`
and `pull-requests: read`. Migration sets these job grants without expanding unrelated jobs.
The provider uses the repository-scoped built-in token for [evidence lookup](testing.md#when-python-can-be-reused);
no PAT or extra secret is needed. The adaptive migration preserves supported
caller group prefixes and separates metadata edits, pushes and dispatches from the PR cancellation
group. Use the [canonical caller](../templates/quality.yml) for new workflows. Custom group
expressions, job-level cancellation on the calling job or push path filters on a PR caller
require explicit repair before rollout. Filtering pushes can leave gaps in history coverage. Deployment callers using `push` and `workflow_dispatch` keep their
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
allowlist and remain unchanged on a second migration. Integrity uses the same strict YAML 1.2 parser
for every workflow. Only job and step `uses` fields identify references; text in scripts and comments
does not. Managed callers also require two-space nesting for block jobs and permission mappings.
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
The existing required `Quality Gate` aggregate requires behavioral verification for PRs targeting the default
branch and pushes to that branch, either fresh or backed by [verified evidence](testing.md#when-python-can-be-reused). Keep that aggregate required with strict up-to-date protection where available. On hosts
without enforcement, review both execution results and current base/head identity before merging.
See [independent testing](testing.md) for events, evidence and failure behavior. No per-consumer
pytest workflow or test-path list is needed. Preserve required runner selection.

## Account for Python analysis files

An engine implementing `repository.python_analysis_scope` accounts for every staged `.py`
and `.pyi` when Python components are declared. A file belongs to one component through its
production path, test paths, source roots or optional `analysis_paths`. These additional paths
are repository-relative globs. Component-local `stub_roots` remain inside the production path.
Selections within one component are deduplicated. Different components selecting the same file
are ambiguous, including when their runtimes match. Ruff lint, formatting and enabled mypy use
the owned files. Production dependency checks keep their production boundary.

Use top-level `[[python_scope_exclusions]]` with a unique lowercase `name`, nonempty `paths`
and a `reason` for intentional omissions. Exclusions apply before ownership. Each file may match
only one exclusion; overlapping patterns within that exclusion are deduplicated. Excluded files
are visible omissions and provide no analysis evidence. Patterns use the existing supplemental
declaration, path and expansion budgets. Escaping, unsafe and empty selections are rejected.
The [manifest template](../templates/quality-gate.toml) shows the declaration placement.

Missing or conflicting owners fail the scope check. An unreadable or incomplete inventory is
`unchecked`, which blocks the Gate. Exact existing waivers for this check use
`relative/file.py::missing_owner`, `relative/file.py::ambiguous_owner` or
`relative/file.py::ambiguous_exclusion`; a waiver for one file and kind cannot cover another.
Unavailable verification cannot be waived. Existing Ruff and mypy exception contracts are unchanged.
Explicit `typecheck = false` still means no typing coverage.

Staged ownership inventories paths without applying managed-edit content capture budgets.
Confined links to ordinary non-Python files are preserved without traversing links. Links to
Python files, directories, missing targets or targets outside the candidate block ownership.
Large analyzer selections retain every owned target. Ruff uses bounded command batches when
needed, while Mypy receives one argument file for a single analysis. If module selection would
collapse an owned implementation and its sibling stub into one module, typing is `unchecked`.
Use an unambiguous layout, such as a separate declaration-only stub root, before retrying.

## Compare environment examples with Python reads

An engine implementing `python.environment_examples` compares a dotenv example with literal
environment keys read by one production Python component. Place each declaration inside its
`[[python]]` table:

```toml
[[python]]
name = "backend"
path = "src"
python_version = "3.12"
dependency_inputs = []
test_paths = []
tests_applicable = false
tests_reason = "This component has no automated tests."
timeout_seconds = 300

[[python.environment_examples]]
name = "backend-config"
example = ".env.example"
sources = ["src/**/*.py"]
```

The engine resolves every source glob to files owned only by that production component; empty,
unsafe or out-of-repository selections are rejected. Overlapping globs within one declaration are
deduplicated, while a Python source cannot belong to multiple environment examples. The check reads
the exact staged candidate and parses each source file using the component's declared Python
grammar. It recognizes literal `os.getenv(...)`,
`os.environ[...]` and `os.environ.get(...)` reads, including standard-library import aliases.
Nested and unreachable branches are included. Environment example values are never evaluated or
included in findings. Blank values, comments, `export` assignments and extra keys are allowed;
duplicate or malformed assignments and missing required keys fail.

Computed keys, conditional or rebound bindings, parse errors and unavailable inputs are
`unchecked` and block the Gate. Wrappers, framework configuration, other languages and runtime
behavior are not analyzed; review those inputs separately. Without a declaration the check is
`not_applicable`, not evidence that the component has no environment dependencies. Exact waivers
identify one finding, for example
`backend-config::src/settings.py::18::missing_key::SERVICE_TOKEN` or
`backend-config::.env.example::4::duplicate_assignment::SERVICE_TOKEN`. Unavailable or
statically incomplete analysis cannot be waived.

Older engines reject the new fields. Adopt them through the reviewed engine/policy update route,
without changing pins solely to exercise a candidate. Existing `source_roots` can account for a
whole auxiliary directory when that established import-root contract fits the repository.

## Adopt documentation checks

Policy v5.2.0 adds shared source-to-Reference coverage, deterministic cross-links, static
example verification and published URL compatibility. Follow the [documentation contract](documentation-checks.md)
to declare relevant public interfaces and project tooling. Update documentation in the same adoption
PR. Missing required evidence blocks immediately. Agent-only instructions stay outside product
cross-link selections. Published sites need the previous immutable release inventory and local tags;
internal Markdown needs no redirect infrastructure. Adopt only after observed provider publication,
updating the policy and workflow pins together. Independent behavioral tests remain required.

## Migrate a schema 1 manifest

`quality-gate migrate` prints a schema 2 proposal without editing files. Review the proposal and
apply the intended changes to `quality-gate.toml` yourself. Then run `validate`, `setup`, and
`doctor` for the consumer. Run `audit` only when the task or applicable instructions separately
require it.

## Local tools and CI pins

[Version](cli.md#version) distinguishes management and repository selection. The consumer manifest selects
the policy release, and each workflow call selects the CI implementation by its full commit SHA.
Updating a machine's local CLI installation or policy cache does not update either repository pin.
Keep local tool maintenance separate from consumer rollout changes.

For command meanings and recovery, see [Operations](operations.md). For Quality Gate's own product
release procedure, see [Release procedure](release.md).
