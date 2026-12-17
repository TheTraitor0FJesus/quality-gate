# Quality policy changes

Change shared behavior at its source: `quality_gate/policy/ruff.toml` and
`quality_gate/policy/mypy.ini` define tool policy; `quality_gate/execution/runner.py` and
its `runner_*` modules own check orchestration and execution;
`quality_gate/core/contracts.py` owns the manifest contract; and
`.github/workflows/quality.yml` owns reusable CI. Keep consumer policy and
workflow pins on their existing immutable releases until an explicit update.

## Change procedure

1. Edit the authoritative policy, runner, contract, or workflow. Do not add a consumer-local Ruff
   or mypy override or duplicate the shared quality CI job.
2. For changes to Dependabot review or auto-merge workflows, inspect the exact
   accepted templates and checks in [integrity_workflows.py](../quality_gate/checks/integrity_workflows.py).
   The checked-in protected controller accepts verified minor/patch update sets.
   See [integration behavior](integrations.md#dependabot-updates). Qualify a compatible
   immutable policy before changing an active caller; template acceptance does not
   establish live activation or repository protection.
3. Review the diff against the shared policy and workflow. Follow
   [the release procedure](release.md) for a public release. Keep behavioral checks
   independent from Gate, as described in [testing](testing.md).

For source discovery, static documentation examples, renderer IDs or published URL compatibility,
use the shared [documentation contract](documentation-checks.md). Its comparisons belong in Gate;
project adapters supply authoritative input and supported tooling.

## Ruff rule decisions

The [pinned stable-rule disposition inventory](ruff-rule-dispositions.md)
classifies every stable rule in the reviewed Ruff 0.16.4 catalog and records why each rule is enabled
or excluded. The policy test checks coverage against the pinned Ruff catalog
and exact selected rule IDs. This catalog is distinct from the development Ruff
pin in `pyproject.toml`; a pin update alone does not qualify file-local evidence reuse. Revisit the inventory when the pin or supported
Python corpus changes.

- `RUF001`–`RUF003` produce confusable-character findings in multilingual
  product text, comments, and docstrings without identifying an identifier
  defect.
- `RUF005`, `RUF007`, `RUF010`, `RUF015`, `RUF019`, `RUF021`–`RUF023`,
  `RUF026`, `RUF028`, `RUF030`, `RUF033`, `RUF034`, `RUF036`, `RUF037`,
  `RUF041`, `RUF046`, `RUF051`, `RUF057`, `RUF058`, and `RUF061` request style,
  ordering, syntax, or micro-optimization changes without an additional fleet
  safety or correctness invariant.
- `RUF013` and `RUF020` overlap the typed-component contract. They enforce
  annotation spelling rather than another runtime invariant.
- `RUF100` is enabled after testing both a stale code in a multi-code `noqa`
  and a suppression that matches an enabled finding. `PGH004` also rejects
  code-free `noqa` comments; broad suppression comments are not accepted.
- `S103` flags ordinary executable permissions such as `0o755`; `S104` treats
  binding to all interfaces as unsafe even where fleet deployment requires it.
- `S310` and `S311` need data-flow context to distinguish allowed URL schemes
  and non-security random selection.
- `S603`, `S606`, and `S607` flag ordinary argument-list and `PATH`-resolved
  tool launches without evidence of shell expansion or untrusted input. The
  shell and injection rules remain enabled separately.

Preview rules remain disabled because their contracts are unstable, and removed
rules are not selectable because Ruff no longer implements them. The selected
rules and scoped exceptions remain defined by
`quality_gate/policy/ruff.toml`.

When changing rule selection, calibrate the candidate against the consumers'
current pinned policies and owned files. Report missing ownership or invalid
manifests as incomplete evidence. Retain task measurements with their candidate
identities in review evidence, rather than treating historical timing samples as
current policy guarantees.

## Mypy boundaries

`quality_gate/policy/mypy.ini` follows analyzable imports and does not suppress missing-import
diagnostics globally. A missing or untyped third-party dependency needs a precise, reviewed boundary;
do not skip first-party modules or use a blanket missing-import exception. The selected checks reject
Any returned through typed interfaces, unparameterized generics, Any imported from untyped modules,
open literal/enum matches, and broad or stale suppressions. The policy does not enable blanket strict
mode.

The unused-awaitable checks only see values whose types Mypy can identify. An explicit `Any` or
dynamic dependency can hide an unawaited value, so those paths remain review gaps. Intentionally
scheduled background tasks should be retained and handled explicitly. Exhaustiveness accepts a
wildcard fallback; where the contract requires distinguishing every variant, use `assert_never` or
an equivalent closed handling and review the domain meaning.

Platform-specific API ignores keep their exact diagnostic code and include `unused-ignore` only where
the supported Linux target makes the underlying attribute disappear. Unsupported native operating
systems are not additional policy targets.
