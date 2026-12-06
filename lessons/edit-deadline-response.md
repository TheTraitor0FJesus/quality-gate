---
id: edit-deadline-response
status: learned
incident: Linux full pytest failed when edit-check returned empty stdout after terminating a timed-out runtime.
expected_layer: independent.pytest
miss_cause: The response writer joined with zero remaining time after cleanup, racing thread scheduling before os._exit.
adaptation: Retain a bounded delivery interval after cleanup consumes the request deadline and test delayed cleanup with delayed thread scheduling.
evidence: test_deadline_response_survives_cleanup_past_work_deadline reproduced empty stdout before the fix and passed afterward; the blocked-output test still passes.
---

# Deadline response delivery

PR #243 run 47638682799 failed in test_deadline_terminates_owned_runtime_descendants.
The failure was JSONDecodeError from empty stdout, after the worker deadline had expired.
The transport used the original delivery deadline after cleanup and could exit before its
writer thread ran. Controlled cleanup and scheduling delays reproduce the same failure.

The writer now receives at least one bounded delivery interval. This does not extend worker
execution or change the deadline response into success. Blocked stdout remains bounded.
