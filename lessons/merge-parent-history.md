---
id: merge-parent-history
status: learned
incident: A synthetic secret in a merge resolution escaped history scanning after removal before the tip.
expected_layer: secrets.history
miss_cause: Ordinary Git log patches omit merge resolutions without an explicit merge diff mode.
adaptation: Request patches against every parent for CI ranges and complete audits as well as native push checks.
evidence: tests/test_secrets.py::test_merge_resolution_removed_before_tip_is_scanned_in_range_and_audit
---

# Merge resolutions belong to the scanned history

The [Linux regression](../tests/test_secrets.py) uses the pinned scanner on a real merge
and subsequent removal. A clean candidate alone cannot establish clean history.
