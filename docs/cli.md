# CLI reference

The console interface is implemented by [cli.py](../quality_gate/cli.py).
See [concepts](concepts.md) for engine selection, candidates and results.

## Invocation

```text
quality-gate [-h] [--root ROOT] <command> [command-options]
```

The global root option selects a repository, otherwise found through Git. Help
prints usage without running checks. Each command accepts its own help option.
Successful checks exit 0, blocking findings exit 1, and unavailable verification
or invalid arguments exit 2. Edit protocols specify their status mappings below.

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

Runs onboarding checks, reachable-history secrets and lesson completion. Requires
complete history and prepared prerequisites. See [verification](concepts.md#readiness-and-verification)
and [lessons](lessons.md).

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

Installs a verified release directory or ZIP, or explicitly downloads a release.
The version option requires an exact version. Rollback changes cache selection,
without changing repository pins. Prune previews old-release cleanup; confirmation
applies it. Source, URL, rollback and prune modes cannot be combined. See
[activation](concepts.md#evidence-and-release-activation) and
[consumer rollback](consumer-setup.md#update-or-roll-back-a-consumer).

## setup

```text
quality-gate [--root ROOT] setup [--cache-dir PATH]
```

Prepares the selected policy and declared runtimes. Run after component or dependency
changes. Modifies cache/runtime state. See [readiness](concepts.md#readiness-and-verification).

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

Prints the installed engine package version, independently of the selected policy.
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
