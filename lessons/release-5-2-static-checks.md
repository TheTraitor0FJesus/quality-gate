---
id: release-5-2-static-checks
status: learned
incident: The v5.2.0 installed-candidate audit rejected Markdown attribute typing and a subprocess lint violation after PR checks passed.
expected_layer: python.component_1.mypy
miss_cause: PR bootstrap used published v5.1.0 policy with skipped imports and older Ruff rules, while release qualification used candidate policy.
adaptation: Narrow Markdown attributes to strings, declare subprocess check behavior, and retain Ruff locations and codes for tests and scripts without exposing message text.
evidence: Candidate-policy mypy and Ruff reproduce the original errors; test_documentation_checks.py covers numeric attributes and test_release_diagnostics.py covers Ruff locations outside quality_gate.
---

# Candidate policy qualification

[Release run 47627109395](https://github.com/TheTraitor0FJesus/quality-gate/actions/runs/47627109395)
failed before publication. PR #242 passed bootstrap checks with published policy v5.1.0.
That policy skips imported types, hiding the numeric variants returned by Token.attrGet,
and does not enable the candidate's PLW1510 rule.

Run static checks against candidate policy when qualifying policy changes. A passing
published-policy bootstrap does not establish candidate-policy compatibility. Keep provider
pins on the published release until publication succeeds.

The audit diagnostic parser previously recognized Ruff locations only under quality_gate/.
It now also retains bounded locations and rule codes under tests/ and scripts/.
Private diagnostic messages remain excluded.
