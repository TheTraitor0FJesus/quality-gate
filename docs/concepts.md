# Understand a Quality Gate result

## Engine and policy selection

Installing a new CLI and updating a repository's rules are separate operations.
The [engine](../GLOSSARY.md#language) implements commands. A repository selects an
immutable policy release through its [manifest](manifest.md#quality). CI also selects
a reusable workflow through a full provider commit SHA.

For example, updating the local CLI leaves the manifest and CI pins unchanged.
Updating a consumer requires a reviewed compatible policy/workflow pair. See
[consumer updates](consumer-setup.md#update-or-roll-back-a-consumer).

## Candidates and working-tree feedback

A local [check](cli.md#check) reads the staged candidate. Editing a file after staging
does not change those indexed bytes. Working-tree edit interfaces instead verify
explicit current files and raw-byte hashes. Their feedback helps an editing session,
but cannot establish a full staged Gate result.

The candidate scan and its requested Git range or audit use the same staged root
`.gitleaks.toml` and `.gitleaksignore`, including their absence. Git supplies the
history, not a second configuration from the checkout or each historical commit.
[Native pre-push](internal-contracts.md#native-hooks) selects these inputs per
outgoing tip. [Edit secret checks](edit-secrets.md) capture current working-tree
inputs instead. All routes require bounded regular files. Without a project
configuration Gitleaks uses its built-in rules. Inline rules, `extend.useDefault`,
native allowlists and ignores remain distinct from exact Gate waivers. Invalid or
ambiguous configuration (including duplicate project rule IDs) and external `extend.path` or `extend.url` (in any case)
make verification unchecked, never a fallback to defaults.

The [edit interfaces](cli.md#working-tree-interfaces) describe those boundaries.
Changing checked content invalidates evidence for that content.

## Readiness and verification

A prepared runtime supplies a component's declared dependencies and tools.
[Setup](cli.md#setup) prepares it; [doctor](cli.md#doctor) inspects prerequisites.
Readiness does not prove that tests or checks ran.

A result can be `passed`, `failed`, `unchecked`, `not_applicable` or `waived`.
`unchecked` means verification could not complete and blocks success. An exclusion
or inapplicable check provides no evidence of analysis. A waiver applies only to its
reviewed finding; it cannot replace unavailable verification.

Use [recovery](operations.md#interpret-and-recover-an-unavailable-result) for missing
prerequisites and [independent testing](testing.md) for behavioral verification,
which v5 runs outside Gate.

## Evidence and release activation

Evidence must match the candidate, engine, tools and configuration used for the
operation. The local [evidence protocol](verification-evidence.md) permits bounded
reuse after fresh identity checks. CI remains authoritative for its own candidate.

Publication produces an immutable release. It does not install a host integration
or change consumer pins. [Release preparation](release.md),
[consumer activation](consumer-setup.md) and host acceptance are separate tasks.
