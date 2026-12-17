# Check the Git index through an isolated snapshot

A working tree can differ from the content selected for a commit, including within
one partially staged file. Materialize the Git index as an isolated candidate and
bind verification to that candidate, so the local Gate checks the proposed commit
without replacing the user's working-tree edits.

## Considered Options

Checking working-tree files directly would verify unstaged bytes and could miss a
problem present only in the index. Temporarily replacing the user's working tree
would make preservation and recovery part of every check. The isolated snapshot
keeps verification inputs separate from those edits.

## Consequences

Snapshot creation, path and mode handling, index-change detection and owned cleanup
are required parts of verification. If the candidate cannot be constructed or its
identity cannot be established, the result is unavailable rather than a pass.
Working-tree feedback remains a separate interface and cannot establish the staged
Gate result.

This records the design introduced by
[exact candidate verification](https://github.com/TheTraitor0FJesus/quality-gate/commit/992b7aea2632a1ebecda9b287aa9fdc72f8b9f70).
The rationale above is reconstructed from that implementation and its regression
tests; the original personal motivation is not independently recorded. This does
not assert that every alternative above was discussed at that time.
The current [candidate concepts](../concepts.md#candidates-and-working-tree-feedback)
and [workspace contract](../internal-contracts.md#workspace-ownership) own behavior.
Implementation belongs to [snapshot.py](../../quality_gate/process/snapshot.py), with
[partial-staging and preservation tests](../../tests/snapshot_feature_split72_cases1.py)
exposed through [test_snapshot.py](../../tests/test_snapshot.py).
