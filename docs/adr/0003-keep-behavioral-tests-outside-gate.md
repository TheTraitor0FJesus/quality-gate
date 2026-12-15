# Keep behavioral tests outside Gate

Full pytest execution inside Gate took an unacceptable amount of time for the owner,
who wants Gate to be a fast quality check. Keep pytest and Coverage execution outside
Gate, while retaining independent behavioral verification before default-branch
merges and publication.

## Considered Options

Keeping the full suite in each local Gate invocation preserves one command for both
quality and behavior, but imposes the full test cost on local commits. Removing that
cost without a separate required test route would lose behavioral verification.
The v5 design separates execution and retains both obligations at their required stages.

## Consequences

A successful local Gate result establishes only the applicable quality checks.
Development tests are selected independently. Default-target PRs require complete behavioral
verification of the proposed merge unless code checks are explicitly not required.
For a verified Markdown-only PR and its proven identical merge, the owner accepts that
tests reading Markdown will not run: their cost outweighs that coverage on this route.
This is an exception, not evidence that tests passed. Repeating every test on other edits
adds latency without checking new Python behavior when both the inputs and prior execution
can be verified. Accept compatible successful provider evidence only in that case; otherwise
run all applicable selections. A path filter alone cannot establish equivalence. Manual full
verification and publication still require fresh execution, including exhaustive Linux
product qualification for release. The existing required CI aggregate combines quality and applicable
test results, so separating jobs does not make a missing test result successful.

Default-branch pushes need the same independent behavioral assurance because direct pushes
can bypass PR checks. Always repeating tests would waste a verified merge; trusting the mere
presence of a PR would miss changed resolutions. Reuse only proven equivalent inputs or the verified exception and scan
new history independently: a reverted secret leaves no trace in the final tree. Retain the edit
trigger for retargets without letting title changes cancel required verification.

This decision expresses a latency goal, not a measured Gate runtime guarantee.
Do not reintroduce full pytest into local Gate as an incidental verification change.
Changes to the test schedule or the quality/behavior boundary need an explicit
reconsideration of this trade-off.

The owner confirmed the latency motivation when this ADR was recorded. The implementation
was introduced by [the v5 testing split](https://github.com/TheTraitor0FJesus/quality-gate/commit/d115a6b4e6a9d79efed570763473f7b3d185ab39).
The current event schedule and evidence requirements live in [independent testing](../testing.md).
Implementation belongs to the [quality workflow](../../.github/workflows/quality.yml)
and [pytest verifier](../../quality_gate/pytest_ci.py). Regression routes are
[quality-only Gate tests](../../tests/test_gate_quality_only.py),
[CI aggregation tests](../../tests/test_ci_separate_pytest.py) and
[release tests](../../tests/test_release.py).
