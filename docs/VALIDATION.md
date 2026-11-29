# Local validation

Executed against the packaged agent code with Python 3.13.5

The tests use synthetic fixtures and simulated API/CLI responses. They do not establish live Flagsmith connectivity, actual warehouse results, or checkout backend compatibility.

```text
test_below_minimum (test_dan1.DetectorTests.test_below_minimum) ... ok
test_dedup_latest (test_dan1.DetectorTests.test_dedup_latest) ... ok
test_distinct_policy_clusters (test_dan1.DetectorTests.test_distinct_policy_clusters) ... ok
test_empty (test_dan1.DetectorTests.test_empty) ... ok
test_ignore_non_approvals (test_dan1.DetectorTests.test_ignore_non_approvals) ... ok
test_ignore_truth_labels (test_dan1.DetectorTests.test_ignore_truth_labels) ... ok
test_invalid (test_dan1.DetectorTests.test_invalid) ... ok
test_invalid_latest_suppresses_previous (test_dan1.DetectorTests.test_invalid_latest_suppresses_previous) ... ok
test_last_25 (test_dan1.DetectorTests.test_last_25) ... ok
test_missing_log (test_dan1.DetectorTests.test_missing_log) ... ok
test_money (test_dan1.DetectorTests.test_money) ... ok
test_normal (test_dan1.DetectorTests.test_normal) ... ok
test_scope_isolation (test_dan1.DetectorTests.test_scope_isolation) ... ok
test_stale_report_invalidated_on_missing_file (test_dan1.DetectorTests.test_stale_report_invalidated_on_missing_file) ... ok
test_suspicious_and_money (test_dan1.DetectorTests.test_suspicious_and_money) ... ok
test_threshold_edges (test_dan1.DetectorTests.test_threshold_edges) ... ok
test_window (test_dan1.DetectorTests.test_window) ... ok
test_actual_loopback_pre_post (test_dan1.SimulatorTests.test_actual_loopback_pre_post) ... ok
test_experiment_mode (test_dan1.SimulatorTests.test_experiment_mode) ... ok
test_http_failure (test_dan1.SimulatorTests.test_http_failure) ... ok
test_mock_requires_permission (test_dan1.SimulatorTests.test_mock_requires_permission) ... ok
test_non_loopback_refused (test_dan1.SimulatorTests.test_non_loopback_refused) ... ok
test_seed_reproducibility (test_dan1.SimulatorTests.test_seed_reproducibility) ... ok
test_wrong_mode (test_dan1.SimulatorTests.test_wrong_mode) ... ok
test_already_protected (test_flagsmith_manager.ManagerTests.test_already_protected) ... ok
test_approval (test_flagsmith_manager.ManagerTests.test_approval) ... ok
test_audit_failure_blocks_writes (test_flagsmith_manager.ManagerTests.test_audit_failure_blocks_writes) ... ok
test_eof_interrupt (test_flagsmith_manager.ManagerTests.test_eof_interrupt) ... ok
test_first_write_failure (test_flagsmith_manager.ManagerTests.test_first_write_failure) ... ok
test_integer_value_preserved (test_flagsmith_manager.ManagerTests.test_integer_value_preserved) ... ok
test_invalid (test_flagsmith_manager.ManagerTests.test_invalid) ... ok
test_invalid_report (test_flagsmith_manager.ManagerTests.test_invalid_report) ... ok
test_nested_value_read (test_flagsmith_manager.ManagerTests.test_nested_value_read) ... ok
test_never_weakens (test_flagsmith_manager.ManagerTests.test_never_weakens) ... ok
test_partial_failure (test_flagsmith_manager.ManagerTests.test_partial_failure) ... ok
test_policy_drift (test_flagsmith_manager.ManagerTests.test_policy_drift) ... ok
test_read_failure (test_flagsmith_manager.ManagerTests.test_read_failure) ... ok
test_rejection (test_flagsmith_manager.ManagerTests.test_rejection) ... ok
test_same_keys_refused (test_flagsmith_manager.ManagerTests.test_same_keys_refused) ... ok
test_v2_approved_cli (test_flagsmith_manager.ManagerTests.test_v2_approved_cli) ... ok
test_v2_cli_failure (test_flagsmith_manager.ManagerTests.test_v2_cli_failure) ... ok
test_v2_reject_no_cli_call (test_flagsmith_manager.ManagerTests.test_v2_reject_no_cli_call) ... ok
test_v2_without_cli_refused (test_flagsmith_manager.ManagerTests.test_v2_without_cli_refused) ... ok
test_verification_mismatch (test_flagsmith_manager.ManagerTests.test_verification_mismatch) ... ok
test_wrong_scope (test_flagsmith_manager.ManagerTests.test_wrong_scope) ... ok
test_foreign_host_refused (test_flagsmith_manager.TransportTests.test_foreign_host_refused) ... ok
test_http_error_redacted (test_flagsmith_manager.TransportTests.test_http_error_redacted) ... ok
test_timeout (test_flagsmith_manager.TransportTests.test_timeout) ... ok
test_bad_optional_data (test_report_format.ReportTests.test_bad_optional_data) ... ok
test_exact_range_and_money (test_report_format.ReportTests.test_exact_range_and_money) ... ok
test_inconsistent_cluster (test_report_format.ReportTests.test_inconsistent_cluster) ... ok
test_live_and_historical_distinct (test_report_format.ReportTests.test_live_and_historical_distinct) ... ok
test_old_report (test_report_format.ReportTests.test_old_report) ... ok
test_no_attestation (test_shared_environment.SharedTests.test_no_attestation) ... ok
test_read_only_without_attestation (test_shared_environment.SharedTests.test_read_only_without_attestation) ... ok
test_required_scope (test_shared_environment.SharedTests.test_required_scope) ... ok
test_scope_drift (test_shared_environment.SharedTests.test_scope_drift) ... ok
test_shared_approved (test_shared_environment.SharedTests.test_shared_approved) ... ok
test_shared_different_keys (test_shared_environment.SharedTests.test_shared_different_keys) ... ok
test_shared_rejected (test_shared_environment.SharedTests.test_shared_rejected) ... ok
test_wrong_name (test_shared_environment.SharedTests.test_wrong_name) ... ok
test_wrong_project (test_shared_environment.SharedTests.test_wrong_project) ... ok

----------------------------------------------------------------------
Ran 62 tests in 3.779s

OK

```
