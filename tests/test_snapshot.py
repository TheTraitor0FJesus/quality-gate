"""Collect the feature tests from their supporting modules."""

import os
from pathlib import Path

import pytest
from snapshot_feature_split72_cases1 import (
	test_candidate_index_identity_stays_bound_to_captured_index,
	test_candidate_rejects_incomplete_snapshot_inputs,
	test_candidate_snapshot_contains_staged_renames_and_deletions_only,
	test_candidate_snapshot_converts_interruption_and_cleans_up,
	test_candidate_snapshot_does_not_register_when_root_allocation_fails,
	test_candidate_snapshot_preserves_index_and_worktree_and_cleans_up,
	test_candidate_snapshot_preserves_partial_staging,
	test_candidate_snapshot_registers_full_owned_root_once_on_normal_exit,
	test_candidate_snapshot_registers_once_after_construction_failure,
	test_candidate_snapshot_registers_root_once_after_body_or_index_failure,
	test_candidate_snapshot_registers_root_when_batch_worker_cannot_start,
	test_candidate_snapshot_rejects_index_mutation_during_verification,
	test_candidate_snapshot_rejects_non_positive_timeout,
	test_candidate_snapshot_rejects_unmerged_index,
	test_candidate_snapshot_reports_cleanup_failure_after_verification,
	test_candidate_snapshot_reports_construction_cleanup_failure,
	test_candidate_snapshot_reports_git_timeout_as_unchecked,
	test_candidate_snapshot_wraps_registration_failure_without_local_cleanup,
)
from snapshot_feature_split72_cases2 import (
	test_candidate_snapshot_batches_preserve_newline_paths_on_posix,
	test_candidate_snapshot_batches_preserve_raw_bytes_unicode_spaces_and_crlf,
	test_candidate_snapshot_deduplicates_shared_file_and_symlink_objects,
	test_candidate_snapshot_preserves_construction_failure_if_registration_fails,
	test_candidate_snapshot_preserves_staged_executable_mode,
	test_candidate_snapshot_propagates_one_absolute_deadline_to_git_batches,
	test_candidate_snapshot_reads_filter_attributes_from_the_staged_index,
	test_candidate_snapshot_registers_allocated_root_after_deadline_expires,
	test_candidate_snapshot_rejects_cached_filter_attribute,
	test_candidate_snapshot_rejects_expired_deadline_before_allocating_root,
	test_candidate_snapshot_rejects_intent_to_add_entries,
	test_candidate_snapshot_rejects_oversized_blob,
	test_candidate_snapshot_rejects_staged_symlink_escape,
	test_candidate_snapshot_stops_preparation_at_the_shared_deadline,
)
from snapshot_feature_split72_cases3 import (
	test_candidate_snapshot_process_count_is_fixed_discovery_plus_two_batches,
	test_candidate_snapshot_reaps_batch_process_at_deadline,
	test_candidate_snapshot_reaps_process_after_invalid_object_response,
	test_candidate_snapshot_reaps_process_after_malformed_attribute_response,
	test_candidate_snapshot_rejects_aggregate_bound_with_valid_blob_size,
	test_candidate_snapshot_requests_repeated_object_only_once,
	test_candidate_snapshot_stops_descendant_holding_real_batch_pipe,
	test_snapshot_materialization_timeout_runs_owned_cleanup,
)
from snapshot_feature_split72_support import _git

from quality_gate.snapshot import candidate_snapshot


@pytest.mark.skipif(os.name == "nt", reason="requires POSIX symlink path semantics")
def test_snapshot_index_path_preserves_symlink_parent_semantics(
	tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
	repository = tmp_path / "repository"
	repository.mkdir()
	assert _git(repository, "init").returncode == 0
	(repository / "first.txt").write_text("first", encoding="utf-8")
	assert _git(repository, "add", "first.txt").returncode == 0
	other = tmp_path / "other"
	(other / "sub").mkdir(parents=True)
	(repository / "link").symlink_to(other / "sub", target_is_directory=True)
	monkeypatch.setenv("GIT_INDEX_FILE", str(other / "index"))
	(repository / "second.txt").write_text("second", encoding="utf-8")
	assert _git(repository, "add", "second.txt").returncode == 0
	monkeypatch.setenv("GIT_INDEX_FILE", str(repository / "link" / ".." / "index"))
	with candidate_snapshot(repository) as snapshot:
		assert (snapshot.root / "second.txt").read_text(encoding="utf-8") == "second"
		assert not (snapshot.root / "first.txt").exists()


__all__ = [
	"os",
	"Path",
	"pytest",
	"test_candidate_index_identity_stays_bound_to_captured_index",
	"test_candidate_rejects_incomplete_snapshot_inputs",
	"test_candidate_snapshot_contains_staged_renames_and_deletions_only",
	"test_candidate_snapshot_converts_interruption_and_cleans_up",
	"test_candidate_snapshot_does_not_register_when_root_allocation_fails",
	"test_candidate_snapshot_preserves_index_and_worktree_and_cleans_up",
	"test_candidate_snapshot_preserves_partial_staging",
	"test_candidate_snapshot_registers_full_owned_root_once_on_normal_exit",
	"test_candidate_snapshot_registers_once_after_construction_failure",
	"test_candidate_snapshot_registers_root_once_after_body_or_index_failure",
	"test_candidate_snapshot_registers_root_when_batch_worker_cannot_start",
	"test_candidate_snapshot_rejects_index_mutation_during_verification",
	"test_candidate_snapshot_rejects_non_positive_timeout",
	"test_candidate_snapshot_rejects_unmerged_index",
	"test_candidate_snapshot_reports_cleanup_failure_after_verification",
	"test_candidate_snapshot_reports_construction_cleanup_failure",
	"test_candidate_snapshot_reports_git_timeout_as_unchecked",
	"test_candidate_snapshot_wraps_registration_failure_without_local_cleanup",
	"test_candidate_snapshot_batches_preserve_newline_paths_on_posix",
	"test_candidate_snapshot_batches_preserve_raw_bytes_unicode_spaces_and_crlf",
	"test_candidate_snapshot_deduplicates_shared_file_and_symlink_objects",
	"test_candidate_snapshot_preserves_construction_failure_if_registration_fails",
	"test_candidate_snapshot_preserves_staged_executable_mode",
	"test_candidate_snapshot_propagates_one_absolute_deadline_to_git_batches",
	"test_candidate_snapshot_reads_filter_attributes_from_the_staged_index",
	"test_candidate_snapshot_registers_allocated_root_after_deadline_expires",
	"test_candidate_snapshot_rejects_cached_filter_attribute",
	"test_candidate_snapshot_rejects_expired_deadline_before_allocating_root",
	"test_candidate_snapshot_rejects_intent_to_add_entries",
	"test_candidate_snapshot_rejects_oversized_blob",
	"test_candidate_snapshot_rejects_staged_symlink_escape",
	"test_candidate_snapshot_stops_preparation_at_the_shared_deadline",
	"test_candidate_snapshot_process_count_is_fixed_discovery_plus_two_batches",
	"test_candidate_snapshot_reaps_batch_process_at_deadline",
	"test_candidate_snapshot_reaps_process_after_invalid_object_response",
	"test_candidate_snapshot_reaps_process_after_malformed_attribute_response",
	"test_candidate_snapshot_rejects_aggregate_bound_with_valid_blob_size",
	"test_candidate_snapshot_requests_repeated_object_only_once",
	"test_candidate_snapshot_stops_descendant_holding_real_batch_pipe",
	"test_snapshot_materialization_timeout_runs_owned_cleanup",
	"candidate_snapshot",
	"test_snapshot_index_path_preserves_symlink_parent_semantics",
]
