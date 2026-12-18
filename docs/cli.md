# CLI reference

The [Linux launcher](../quality_gate/install.py) shares the command parser with [cli.py](../quality_gate/cli.py).
See [concepts](concepts.md) for engine selection, candidates and results.
The installed launcher and bootstrap support Linux x86-64 execution, including WSL and Linux
containers. Native Windows and macOS are unsupported; the launcher rejects them rather than
dispatching to Linux-specific operations. Linux ARM64 distribution is not currently supported.

## Invocation

```text
quality-gate [-h] [--root ROOT] <command> [command-options]
```

The global root option selects a repository, otherwise found through Git. Help
prints usage without running checks. Each command accepts its own help option.
Successful checks exit 0, blocking findings exit 1, and unavailable verification
or invalid arguments exit 2. Edit protocols specify their status mappings below.

## install

```text
quality-gate install [--version vMAJOR.MINOR.PATCH]
```

After [bootstrap](../README.md#first-check), run anywhere to update the launcher and
management engine from the same stable immutable release. The default is the latest;
`--version` selects an exact tag for both. The release must provide `quality-gate.pyz`
and the Linux ZIP. This requirement does not change repository policy selection.

The launcher compares its embedded zipapp with GitHub's SHA-256. If different, it
downloads and verifies the new zipapp and runs it to install the selected engine.
Only after success does it atomically replace each launcher command. A failed
download or failed installation leaves the existing commands in place.
The launcher checks the ZIP against GitHub's SHA-256, matches its source to the
release tag and verifies the contents and Linux x86-64 inventory. Normal and recovered
releases use the same checks, independent of release notes and Actions retention.

The engine resolves its dependencies offline in its own environment. Status goes to
stderr; exit 0 and `install: ready` identify the management engine. Failure exits 2.
Older engines remain available. No repository, hook, workflow pin or global Python
package is changed.

## release prepare

The launcher uses the management engine, not the repository policy, for this command.
Select a release containing the preparation command; v5.2.0 predates it.

```text
quality-gate [--root ROOT] release prepare patch|minor|major
quality-gate [--root ROOT] release prepare --resume
quality-gate [--root ROOT] release prepare --undo
```

Prepares a normal SemVer increment from the current valid `.release/version.toml` and updates every
projection in `.release/publisher.toml`. TOML dotted keys, JSON dotted keys and single literal Python
assignments support optional prefixes. The command parses data without importing repository code.
It preserves unrelated bytes, comments, line endings and file modes. It reports old/new versions and
changed paths. It edits working-tree metadata without staging, committing, tagging, networking,
publishing, changing notes or advancing selected policy/workflow pins. See
[release activation](concepts.md#evidence-and-release-activation).

An optional `.release/preparation.toml` declares schema 1 and `registrations`, each with `path`,
`key` and `kind`. A `version-map` adds `v<new>` mapped to `<new>` to a literal Python dictionary.
A `candidate-policy` extends a literal `frozenset` with `v<new>`; a `historical-policy` retains
`v<old>`. These require unique multiline literals and preserve existing entries. This provider-owned
configuration declares deterministic bookkeeping; generic consumer preparation has no provider
source-path rules. Version projections still own scalar updates.

Preparation validates the complete edit plan before version writes and retains it in
`temp/release-prepare.json`. Missing, duplicate, inconsistent or unsupported fields and unsafe
symlink/reparse paths fail. A pending working-tree version or a committed bump relative to the
known remote default base prevents a repeated bump. A retained journal also prevents repetition.
Exit 2 means incomplete preparation, with recovery guidance, never partial success.

After an interrupted write, `--resume` completes that exact plan and `--undo` restores its original
metadata. Both revalidate the plan and all current files. Concurrent user changes block recovery
and remain untouched. Reconcile such changes with the retained before/after bytes manually before
retrying. A stale `temp/release-prepare.lock` requires confirming that its recorded process has exited
before removing only that lock. Never remove an active preparation's lock.

Preparation requires hard links between the edited files and the repository's `temp/` directory.
Each replacement retains the original file under `temp/release-original-<id>-<name>`, including
after undo. A writer that already had the original open can still change this copy. If preparation
detects such an edit, it reports the recovery path and stops. Check these copies for later edits
after other writers close their files. Remove them only after reconciling those edits.
If `temp/` moves during preparation, locate the original directory and restore its journal
before retrying. Keep any replacement journal separate.

Preparation uses an exclusive lock. It briefly moves each original to
a sibling named `.release-held-<id>` and installs the new file only if the name is still free.
If another writer takes the name or the process stops during this step, keep both files.
Compare the saved file with the journal before restoring a missing original or reconciling
conflicting edits. Then resume or undo the plan.

To choose a different increment before committing, undo the previous preparation and prepare again.
After committing, retain the journal until the candidate is resolved; a changed HEAD requires manual
reconciliation rather than undoing committed metadata. Once the candidate has been merged or
abandoned and the journal reconciled, remove only that old journal before preparing another release.
The command cannot infer publication from a local commit. See [source preparation](release.md#prepare-a-candidate).

## check

```text
quality-gate [--root ROOT] check [--verbose] [--profile] [--base BASE] [--head HEAD]
```

Checks the staged candidate with the selected release and prepared runtimes.
Verbose output includes all statuses and safely collected redacted findings.
Profiling adds timing observations. CI range scanning uses verified base/head
references; head defaults to HEAD. Does not execute pytest or Coverage.
See [candidate scope](concepts.md#candidates-and-working-tree-feedback).

## audit

```text
quality-gate [--root ROOT] audit [--verbose]
```

Runs onboarding checks and reachable-history secret analysis. Requires complete history
and prepared prerequisites. See [verification](concepts.md#readiness-and-verification).

## format

```text
quality-gate [--root ROOT] format <repository-relative-path>...
```

Applies pinned Ruff formatting to explicit Python paths and changes working-tree
files. Stage the result before checking the [candidate](concepts.md#candidates-and-working-tree-feedback).

## validate

```text
quality-gate [--root ROOT] validate
```

Validates the manifest without provisioning policy or runtimes. See
[selection](concepts.md#engine-and-policy-selection) and [manifest reference](manifest.md).

## migrate

```text
quality-gate [--root ROOT] migrate
```

Prints a schema 2 migration proposal without editing files. Apply it through
[consumer migration](consumer-setup.md#migrate-a-schema-1-manifest).
See [selection](concepts.md#engine-and-policy-selection).

## sync

```text
quality-gate sync (--source PATH | --url URL) [--version RELEASE] [--cache-dir PATH]
quality-gate sync --rollback [VERSION] [--cache-dir PATH]
quality-gate sync --prune [--confirm] [--cache-dir PATH]
```

The Linux launcher verifies local ZIPs against the provider digest and directories against
the verified published inventory. Supply the matching tag for a historical source.
The URL form requires the exact GitHub Linux asset URL and tag. Source ingestion may
require network access; it does not trust a local manifest as publication evidence.
The engine API and CI retain their explicit cache ingestion routes.
The version option requires an exact version. Rollback changes cache selection,
without changing repository pins. Prune previews old-release cleanup; confirmation
applies it. Source, URL, rollback and prune modes cannot be combined. See
[activation](concepts.md#evidence-and-release-activation) and
[consumer rollback](consumer-setup.md#update-or-roll-back-a-consumer).

## setup

```text
quality-gate [--root ROOT] setup [--cache-dir PATH]
```

The launcher reads the working-tree manifest, obtains any missing exact engine and policy,
and prepares this worktree's declared runtimes. Component dependencies can require network
access. A ready result is not a successful check. Run after component or dependency
changes. See [worktree storage, replacement and migration](runtimes.md#storage-and-replacement)
and [readiness](concepts.md#readiness-and-verification).

## doctor

```text
quality-gate [--root ROOT] doctor [--cache-dir PATH]
```

Inspects policy and runtime prerequisites without preparing them. Missing prerequisites
exit 2 with recovery guidance. See [readiness](concepts.md#readiness-and-verification).

## runtimes

```text
quality-gate [--root ROOT] runtimes --json [--cache-dir PATH]
```

Emits a read-only schema 1 inventory. See [result schema](runtimes.md) and
[readiness](concepts.md#readiness-and-verification).

## version

```text
quality-gate version
```

The launcher reports the management default and working-tree selection separately;
neither establishes readiness. Direct engine invocation prints the engine package version.
See [selection](concepts.md#engine-and-policy-selection).

## Working-tree interfaces

Each command reads one bounded UTF-8 JSON request from stdin and emits one JSON
result. They use current working-tree identities rather than a staged snapshot.
See [candidate scope](concepts.md#candidates-and-working-tree-feedback).

| Entry | Contract |
| --- | --- |
| `quality-gate edit-check` | [Ruff phases, result and limits](edit-check.md) |
| `quality-gate-edit` | Alias for the Ruff edit interface |
| `quality-gate edit-types` | [Whole-component typing and cancellation](edit-types.md) |
| `quality-gate edit-secrets` | [Secrets, exact waivers and redaction](edit-secrets.md) |
| `quality-gate edit-integrity` | [Conflict markers and exact waivers](edit-integrity.md) |

## edit-setup

```text
quality-gate edit-setup --policy-release RELEASE [--cache-dir PATH]
```

Explicitly provisions the exact released native Ruff for offline edits. Edit requests
do not provision tools or runtimes. See [readiness](concepts.md#readiness-and-verification)
and [Ruff interface](edit-check.md).
