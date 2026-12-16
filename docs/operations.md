# Quality Gate operations

This guide summarizes the regular CLI choices. Read each command's `--help` for its exact options.
The manifest and current immutable release determine which checks and tools are available.

## Choose a command

Use the [CLI reference](cli.md) for invocations, options and effects.
For a first result, follow the [quick start](../README.md#first-check).
For installation, component changes or policy rollback, follow
[consumer setup](consumer-setup.md). The [selection concepts](concepts.md#engine-and-policy-selection)
explain why local cache rollback alone does not change repository pins.

## Interpret and recover an unavailable result

`unchecked` means verification could not complete. It is not a pass. Restore the missing or stale
prerequisite named in the result, then repeat the affected operation. Common examples are a
missing policy release, an unavailable component runtime, an invalid manifest, an unreadable
candidate, or exhausted resources. Do not replace unavailable verification with a waiver.

`check` operates on the staged candidate. If that candidate changes, the old result does not cover
the new candidate. Agent execution and authorization follow the global instructions.

Snapshot preparation limits staged blob data to 1 GiB across the candidate and its temporary
object copies. Exceeding this limit produces an unchecked result. The Gate removes the object
copies with the snapshot during its cleanup phase.

## Recover installation and setup

Run `quality-gate version` to distinguish the management default from the working
selection. Repeat [bootstrap](../README.md#first-check) for launcher damage or
[install](cli.md#install) with the exact tag for a missing or damaged engine.
Restore access to the named path first for permission errors. Do not delete unknown
directories, locks or historical releases. If ownership cannot be verified, preserve
the affected state and restore a trusted backup.

When staged inputs differ, compare `git diff -- quality-gate.toml` and the named
dependency files with the intended index. Reconcile only the relevant content before
running `quality-gate setup`. It prepares working bytes, not a second staged environment.
Retry the original check. Unrelated unstaged edits need not be staged.

## Local Gate wait settings

Use the [local queue contract](local-gate-queue.md) for admission slots,
queue timeout, Ruff thread limits and enclosing launcher budgets.

## Profile a staged check

The v5 engine runs quality checks only. `check`, `check --profile`, `audit` and the native
commit hook never execute pytest or Coverage. They retain dependency analysis of the declared
test paths and check runtime readiness. A successful Gate is evidence of code quality checks;
it does not establish that tests passed. Run behavior tests through the independent test runner.
The shared CI and release routes are described in [independent testing](testing.md).

Run `quality-gate check --profile` from the repository root after staging the candidate. Use
an engine that lists the flag in `quality-gate check --help` and the runtime selected by the
staged manifest. The report shows local admission wait separately from elapsed time after
admission. If admission fails, the profile shows the wait and indicates that verification
did not start. Elapsed time includes cleanup. The value `command_ms` measures time spent
supervising subprocess calls within a stage. Stage timings can overlap because some
stages contain others.

The profile reports the quality checks executed in this operation. The normal check and commit
hook omit detailed timings. Pytest outcome totals, test phase timings and Coverage reports belong
to the separate test execution result.
