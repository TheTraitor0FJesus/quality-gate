# Escaped-defect lessons

A [lesson](../GLOSSARY.md#language) records an escaped defect and the check adaptation.
See [verification meaning](concepts.md#readiness-and-verification). Store one reviewable English Markdown file per incident in `lessons/`. The file
must use this front matter:

```markdown
---
id: incident-2026-01
status: open
incident: A defect reached the default branch.
expected_layer: repository.git.conflict_markers
miss_cause: The candidate check did not cover this input.
adaptation:
evidence:
---

# Incident

Add context and links to the incident here.
```

`status` is `open` or `learned`. Completion is determined by nonempty adaptation and
evidence fields, independently of this label. Open lessons remain visible and do not block an ordinary
consumer remediation commit. The audit and Quality Gate release controller require every lesson
to contain both a concrete `adaptation` and verification `evidence`. A malformed or duplicate
lesson is unchecked and blocks completion. `lessons/README.md` is reserved for directory
guidance and is not parsed as a lesson. The Quality Gate release controller must call
`ensure_release_ready` before creating a Quality Gate release. Consumer policy sync deliberately
does not call this controller.

## Maintainer routes

[lessons.py](../quality_gate/lessons.py) owns parsing and readiness, with regression
coverage in [test_lessons.py](../tests/test_lessons.py). These records are inputs to
Gate audit and release readiness, rather than a second architecture specification.
Retain incident context and regression evidence when an implementation changes.
