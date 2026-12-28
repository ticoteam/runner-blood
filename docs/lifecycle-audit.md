# Lifecycle coverage audit, 2026-12-28

I compared the 107 non-keeper links in `tests/lifecycle_coverage.json` with individual assertions at [the pinned runner](https://github.com/ticoteam/tico/tree/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/src). A related scenario can pass while a second observable outcome fails. I removed 65 links with that risk. The table identifies an unmet assertion for each one. An omission here describes the evidence and does not establish a runtime defect.

The 42 remaining links include the ten EveryState schedules. Those establish model actions and state transitions within the simulator. They leave OS process liveness, real scheduling and wall-clock timing unproved. Five drain links now depend on `tests/lifecycle.py` instead of the original unit examples. The extended `graceful_drain` checks cutoff boundaries for active and waiting turns, separate update and stop timeouts, continued refusal during shutdown, repeated drain requests, one count per return and admission after a failed update.

This is a static review. Each retained link still requires its hosted step to pass on the revision being measured. Keeper changes are tracked separately.

## Links returned to partial coverage

Paths are relative to `runner-rs/src` at the pin. Test names refer to the original Rust cases. These are independent of any additional checks in other suites unless those checks are included in the linked result.

### `execute/tests.rs`

* `burst_checkout_requires_a_clean_tree_published_to_base` — Publication checks an unsafe repository name. A valid but different repository is refused on readiness or admission only, leaving the publication check untested.

### `readiness.rs`

* `burst_preparation_reaches_the_heartbeat` — The heartbeat assertions require the preparation ticket and publication flag but omit the accompanying harness.

### `lease.rs`

* `a_definite_refusal_ends_the_renewals_and_marks_the_lease_lost` — The unit test sets done before the next renewal window. It does not count requests after a definitive refusal.

### `follow.rs`

* `deferral_statuses_obey_the_due_and_claim_rules` — Due times and claims are checked. The heartbeat must also preserve each deferred state and its error.
* `unfinished_drains_release_claims_on_the_short_schedule_and_reset_after_a_new_release` — Delays reset in one process. The pinned case reloads persisted status and matches outcomes to the original release after restart.
* `a_checkout_without_a_drain_timeout_keeps_claims_closed_until_its_turns_finish` — The zero-timeout trace covers a planned checkout. It omits the old server claim window and absence of a deferred status in that mode.
* `a_docker_runner_holds_work_until_the_updater_reports_how_an_unsettled_update_ended` — The updater becomes unreachable in one trace. A persisted hold must survive a restart and missing or older outcomes, then clear on the matching rollback.

### `jobs.rs`

* `a_job_runs_in_its_folder_with_a_bare_environment_and_reports_its_log_files_and_end` — The environment and archive cases omit the working directory check and the unassigned report’s omitted fields.
* `a_command_cut_off_is_reported_and_runs_again_only_as_a_new_assignment` — A restartable assignment leaves a directory, but its successor never reads prior progress. The nonrestartable variant also needs a restart check.
* `a_planned_restart_waits_for_a_job_that_may_not_run_twice_and_starts_no_other` — The checks omit admitting restartable work during closing and releasing the hold after natural completion.
* `a_checkout_a_stopped_runner_left_is_deleted` — The checkout test covers recovery of an assigned job. The pin separately removes an orphan checkout left by a stopped runner.

### `job_repo.rs`

* `a_checkout_is_one_commit_with_no_remote_no_other_branch_and_no_token` — The test checks the Git config for a marker. The pin checks all checkout bytes, missing commits and unsafe repository names.

### `inbox_rewrites.rs`

* `claude_cli_args_sets_low_effort_only_for_sonnet_5_6_and_haiku_5_5` — The two positive models are covered. The negative model omits the near-miss Sonnet and Haiku versions.
* `drain_protocol_drains_at_least_six_and_enforces_hard_cap_and_budget` — The cap and budget use invalid jobs. No assertion requires six successful rewrites or completion of a valid in-flight job across the budget.
* `wake_while_busy_finishing_triggers_fresh_serial_drain_without_concurrency` — Ordered completions do not bound concurrent claims, hold a failing completion or verify cancellation of queued wakes on stop.
* `claude_logins_poll_triggers_non_blocking_only_on_boolean_true` — The true hint is exercised without holding a claim open to show polling returns before the claim completes. Missing hints also need a check.

### `sidejobs.rs`

* `a_crashing_job_backs_off_and_one_that_ran_a_while_starts_over` — The backoff test checks the first two retries and eventual cap. It skips the intermediate delays and a clean early exit after failures.

### `capture.rs`

* `frames_are_kept_both_ways_with_secrets_masked_in_every_form` — Redaction is checked in memory. The pin additionally checks provider, exact direction sequence, false truncation and deletion of the capture file.
* `a_frame_past_the_cap_is_skipped_and_later_ones_still_fit` — Dropped bytes and the later frame are checked without bounding the final serialized size or requiring the reported truncation flag.

### `afterwatch.rs`

* `a_late_reply_goes_to_its_attempts_wake_scrubbed_and_says_whether_the_bot_woke` — The late reply checks masked questions and a wake count. It does not require the non-sensitive part of the reply text to survive masking.
* `after_a_restart_a_turn_that_held_secrets_gets_one_wake_with_its_output_withheld` — The restart case kills a held command. It omits the successful exit code and preserved scrubbed description after restart.
* `without_a_restart_the_output_is_sent_scrubbed` — The active case scrubs the description. Its output contains no sensitive marker to test masking within an otherwise preserved tail.

### `browser/cdp.rs`

* `a_reply_finds_its_waiter_and_an_event_or_unknown_id_goes_nowhere` — The waiter IDs match but reply payload delivery is unchecked.
* `a_reply_in_many_reads_and_the_one_after_it_in_the_same_read_both_arrive` — Two small ID frames exercise splitting. The pinned case also checks a three-MiB payload and the next result body.
* `call_after_reader_exit_fails_immediately` — The pending count precedes the failed call. A leak created by the call itself would pass.
* `send_error_forgets_pending_while_reader_is_open` — A late reply runs before the pending count check and could consume a leaked waiter. Immediate cleanup is unchecked.

### `screen.rs`

* `the_display_override_is_a_colon_and_a_number` — The fixture omits blank overrides and propagation of the invalid display reason to readiness.
* `a_display_another_x_server_holds_is_passed_over` — Only a live lock is skipped. The separate socket-only holder and reported owner are unchecked.
* `a_stale_lock_and_socket_leave_the_display_free` — An inactive synthetic holder does not exercise a dead socket or a lock naming PID zero.
* `every_display_in_use_says_so` — Exhaustion is asserted without the successful explicit override outside the exhausted range.
* `readiness_includes_active_turn_displays_only_when_hub_supports_them` — The supported result checks only the count. The pin verifies the contents of each display row.
* `concurrent_turns_receive_distinct_displays_and_clean_up_on_drop` — One slot is reused. Directory cleanup and an empty reservation set after both drops are unchecked.

### `browser/mod.rs`

* `a_profile_is_one_safe_directory_name` — Traversal is refused but the profile boundary, punctuation, and forbidden starting characters lack negative cases.

### `gateway_relay.rs`

* `a_runner_without_isolation_hands_a_turn_no_relay` — The synthetic refusal does not check environment cleanup or zero upstream credential requests.
* `a_redirect_is_neither_followed_nor_handed_on` — A 502 alone says nothing about a forwarded Location header or a request to the redirect target.

### `mcp.rs`

* `granted_servers_never_share_a_name_nor_take_ticos_own` — Deduplication and reserved names are checked. Two different keys on one endpoint must also survive as separate connections.
* `servers_for_a_run_need_their_granted_variable_and_each_harness_takes_its_transports` — The fixture lacks the full transport matrix, including Claude SSE acceptance and Codex refusal diagnostics.

### `cloud_machine.rs`

* `the_marker_base_writes_names_this_runners_user` — The unnamed marker accepts the default user. The paired rejection of a different user for that same marker is missing.

### `perbot.rs`

* `a_run_gets_the_servers_it_holds_credentials_for_and_says_why_not_for_the_rest` — The Codex refusal is checked without verifying that Claude accepts the additional server for the same grants.
* `a_granted_mcp_tool_reaches_the_run_whatever_bot_yaml_says` — The merge checks omit a grant arriving with no bot declaration.

### `placement.rs`

* `a_returning_bots_old_clone_is_brought_up_once_and_a_diverged_one_is_kept` — Fast-forward, divergence and generation reuse are checked without the untracked file that the pin requires to permit fast-forward.

### `searches.rs`

* `a_turns_search_is_ended_on_the_second_look_and_the_runners_own_is_left` — The second look ends the controlled job. No concurrent runner-owned search is checked for survival.

### `repositories.rs`

* `malformed_mirrors_and_old_ref_locks_are_reported_without_replacement` — The test preserves malformed metadata but omits the diagnostic details, repair followed by normal fetching and absence of backup replacements.

### `gitlocks.rs`

* `old_config_index_and_ref_locks_stay_and_the_failed_git_command_reports_them` — Lock preservation is checked without distinguishing open and closed descriptors or checking age, location and absence of backups.
* `linked_worktree_lock_stays_and_base_index_is_unchanged` — The base index and lock survive. The pin also verifies checkout ownership, exact lock diagnostics and unchanged draft contents.

### `gittests.rs`

* `a_restore_path_that_is_a_symlink_or_a_file_is_left_as_it_is` — The test checks replacement inodes but omits preservation of file contents and a real link target, plus absence of a moved-aside copy.
* `a_restore_path_holding_a_working_git_checkout_is_never_moved` — Branch and inode checks omit preservation of unsaved file contents, refusal detail and absence of a moved-aside copy.
* `a_failed_session_restore_keeps_its_backup_without_replaying_it` — The saved draft survives a blocked restore. The test never deletes a recovered draft and reopens to prove it stays deleted.
* `the_session_worktree_cap_evicts_the_oldest_idle_checkout_and_restores_its_work` — The main drafts are restored. Build-output exclusion and preservation of a preexisting user stash are unchecked.
* `no_session_worktree_is_made_under_5_gb_free_but_one_already_made_is_used` — The low-space case omits the diagnostic and absence of both a new path and a branch after refusal.
* `a_turns_worktree_add_checks_out_sets_up_and_then_finds_it_ready` — The local setup count omits short task resolution, ordered hub link patches and zero extra patches on repeated add.
* `a_failed_setup_is_kept_until_worktree_setup_runs_it_again` — The failed setup persists locally. Failure detail, hub link transitions and executed setup output are unchecked.
* `an_attached_worktree_is_registered_and_certified_ready` — The local branch and grants do not establish the registration request, ready patch, expected head or local proof.
* `fetching_a_bots_repository_clones_it_and_leaves_no_half_clone` — The happy clone and existing checkout do not exercise interrupted staging, empty upstream or failed clone cleanup.

### `worktrees.rs`

* `worktree_paths_stay_inside_the_workspace_and_outside_repos` — Path refusal omits build artifact classification, sensitive filename detection and the work-in-progress branch format.

### `watchers.rs`

* `events_are_checked_capped_and_the_rest_is_the_log` — The cap and two log fragments are checked without requiring exact rejected lines, field length truncation and normalized valid events.
* `an_incident_flag_reaches_the_server_only_when_it_is_true` — The unit test only searches for a field name and rejects a string. False omission and a true value are checked separately in the worktree suite, so unit success alone is insufficient.

### `isolation.rs`

* `off_without_a_bot_uid_and_for_the_supervisor_itself` — Identity selection omits malformed UID handling, launch prefix, and supplementary groups for lease owner, sibling and later borrower.

### `sandbox.rs`

* `the_runner_exits_only_after_an_unbroken_idle_time` — Busy and settling are covered. Invalid timeout strings and a negative timeout are never exercised as disabled.

### `turn_limits.rs`

* `the_scope_is_named_for_the_attempt_and_the_harness_pid` — The attempted and malformed stems are covered. There is no PID-only case with neither attempt nor stem.
* `v2_job_verifies_parent_slice_and_fails_closed` — Synthetic slice checks omit manager failures, invalid job arguments, the job stem length and the exact ceiling.

### `turn_sweep.rs`

* `a_kept_tree_stays_whole` — The fixture checks a candidate set. It never observes a kept shell and its worker survive an actual sweep while a stray exits.
* `a_group_whose_leaders_pid_went_to_another_process_is_left_alone` — The synthetic candidate filter omits the independent observations of a surviving leader and tool after a sweep.

### `fetch_fresh.rs`

* `a_turn_fetches_each_repository_once_and_every_turn_fetches_its_own` — Fetch modes do not show which pushed files arrive after a freshness timeout or outside a turn.
* `a_chat_turn_starts_on_the_runners_recent_fetch_and_fetches_behind_it` — The background ref is checked without verifying worktree content through first chat, next chat, placement change and expiry.
