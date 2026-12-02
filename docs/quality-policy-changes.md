# Quality policy changes

Change shared behavior at its source: `quality_gate/policy/ruff.toml` and
`quality_gate/policy/mypy.ini` define tool policy; `quality_gate/runner.py` and
its `runner_*` modules own check orchestration and execution;
`quality_gate/contracts.py` owns the manifest contract; and
`.github/workflows/quality.yml` owns reusable CI. Keep consumer policy and
workflow pins on their existing immutable releases until an explicit update.

## Change procedure

1. Edit the authoritative policy, runner, contract, or workflow. Do not add a consumer-local Ruff
   or mypy override or duplicate the shared quality CI job.
2. For changes to Dependabot review or auto-merge workflows, inspect the exact
   accepted templates and checks in `quality_gate/integrity_workflows.py`.
   The active legacy route permits only non-draft patch updates without security
   advisories. The provider-only replacement in
   `templates/dependabot-auto-merge.yml` permits verified minor/patch update sets,
   including security fixes. Its reviewed fingerprint is owned by
   `quality_gate/integrity_workflows.py`; altered templates remain rejected.
   Follow the activation order below before replacing the active workflow.
3. Review the diff against the shared policy and workflow. Follow
   [the release procedure](release.md) when preparing a public release.

## Protected Dependabot activation

The replacement is prepared for this provider repository. It is not active merely
because the template or its policy approval is merged. Keep the existing active
workflow until a compatible immutable policy release is qualified and published.
Do not edit an old release or bypass the pinned policy to activate the template.

1. Run the focused legacy workflow tests and
   `tests/test_dependabot_auto_merge.py` through the installed test CLI. Qualify the
   complete CI candidate in its feature branch before release. Performance
   baselines for the separate Gate work remain deferred until the owner's work
   through #72 is merged. Keep pending verification separate from completed checks.
2. Qualify and publish a release that accepts the protected template, following
   [the release procedure](release.md). Advance the provider's policy through its
   reviewed activation route. Keep other consumer pins unchanged.
3. In a subsequent reviewed activation change, copy
   `templates/dependabot-auto-merge.yml` to
   `.github/workflows/dependabot-auto-merge.yml`. Remove the old
   `.github/workflows/dependabot-review.yml` route in that same change. The new
   controller requests owner review for manual updates; leaving both routes
   active would also request review for routine updates. Preserve the independent
   no-release decision workflow.
4. Confirm repository auto-merge is enabled, effective strict rules require
   `Quality Gate`, and the automation App has no protection bypass. Use the
   existing App variables and secret, scoped to this repository with Contents
   and Pull requests write permissions. The controller obtains read-only
   metadata with the built-in token and makes authorized writes with the App
   token so post-merge workflows can receive normal events.
5. Verify the activated route with permitted integration evidence. Cover routine
   and security minor/patch updates, mixed or major groups, unknown metadata,
   stale heads, draft/base changes, missing or failing required checks, and
   downstream push and closed-PR events. Never merge a real PR or dispatch a
   release solely to prove the workflow. Report unobserved live behavior.

The controller executes no repository checkout or PR code. It clears previous
auto-merge authorization on handled updates, verifies every dependency's update
type, re-reads the current PR and effective rules, then supplies
`expectedHeadOid` to GitHub's auto-merge mutation. Required checks and reviews
remain enforced by GitHub. Missing credentials, metadata, protection or head
identity stop authorization. Major and unclassified updates stay manual.

To roll back activation, restore the previous reviewed workflow and review route
in a new change. The new policy retains legacy-template acceptance, so rollback
does not require editing an immutable release or weakening protection.

## Ruff rule decisions

The [pinned stable-rule disposition inventory](ruff-rule-dispositions.md)
classifies every stable rule in Ruff 0.16.4 and records why each rule is enabled
or excluded. The policy test checks coverage against the pinned Ruff catalog
and exact selected rule IDs. Revisit the inventory when the pin or supported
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

For Issue 218, the candidate policy was calibrated against each valid consumer's
currently pinned release, using the same Ruff 0.16.4 binary and owned files:

| Consumer | Pinned release | Owned files checked | Existing findings → candidate findings | Calibration |
| --- | --- | ---: | ---: | --- |
| ARGUS_BRAIN | v4.6.0 | 6 | 0 → 2 (`PIE810`: 1, `RUF100`: 1) | Complete |
| ARGUS_WEB | v4.8.0 | 82 | 14 → 79 | Complete; 65 added findings across `BLE001`, `DTZ005`, `DTZ007`, `PGH003`, `PLR0912`, `PLW0603`, `PLW1510`, `PLW2901`, `PT012`, and `RUF100` |
| ARGUS_tracker_multiuser | v4.7.0 | 106 | 0 → 194 | Partial; two Python files are missing manifest ownership |
| ARGUS_TG | — | — | — | Blocked; an expired workflow waiver prevents manifest validation, so Ruff was not run |

No consumer code or release pins were changed. The tracker result excludes the
two unowned files, and the TG result is not inferred from an unverified scope.
The full per-file evidence and manifest identities from this calibration are in
`temp/issue218-consumer-corpus.json` in the task workspace; these findings need
consumer-owner review before any release activation.

The BRAIN timing check used the same six files and pinned Ruff binary after a
warm-up, with three runs per policy. Baseline times were 21.534, 23.121, and
22.261 ms (median 22.261 ms); candidate times were 24.539, 25.724, and
24.638 ms (median 24.638 ms). The observed candidate median was 2.377 ms
(10.7%) higher on this small, warm-cache corpus. WEB and tracker each had only
one timing pair, so these measurements do not support a general performance
claim.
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
the target platform makes the underlying attribute disappear. This lets Linux and Windows checks
share the policy without weakening unrelated diagnostics.
