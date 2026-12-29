# Provider assertion audit

The comparison target is `runner-rs` at `c4cf6bd11319fd042c6d2156ad8bdc991ba35327`. The inventory promotes a mapped test when its named CI step succeeds. Removing a direct mapping leaves the reference test visible in the inventory, with the source module's partial status. The independent test continues to run.

The initial pass withdrew 53 direct mappings and revised 39 entries to point to more specific assertions or CI steps. Subsequent context tests restored four mappings, and closer comparison of two replacement cases moved those to partial. A green step covers the listed assertions only. The evidence inventory for a given hosted revision determines which checks actually passed.

## Added and tightened evidence

| CI step | Assertion location | Behavior checked |
| --- | --- | --- |
| `unit` | `src/providers/audit_tests.blood` | ACP negotiates resume, load or replacement against the current peer. Permission replies preserve IDs, reject durable or unusable options and cancel choice and form questions. |
| `unit` | `src/providers/audit_tests.blood` | Pi gets one completion whether it consumed a steer or needed another prompt. Codex repeats a dropped rate reading after compaction and retries with no outstanding failed command. |
| `unit` | `src/providers/audit_tests.blood` | Claude backgrounds only a root agent, completes under paid overage, reports an assistant-only limit, and leaves price unknown for absent, malformed or regressing starting counters. |
| `unit` | `src/providers/claude_failure_tests.blood` | Status-only 429 and 529, 402 credit refusals, 413 precedence, authentication flags and an unsupported version. Cooldowns cover absolute UTC conversion from two text sources, a wrapped 503, a missing result and invalid durations. |
| `process` | `tests/providers/process.py` and `tests/providers/fake-provider` | A parent spends 0.50. The branch reports a cumulative 0.625 and owes 0.125. A parent resume reports 0.75 and owes 0.25. Each turn sends one usage row. The persisted session still belongs to the parent. |
| `process` | Same process fixtures | Codex approval policy and reviewer are checked on thread start, turn start and thread resume. A partial weekly reading and a full model-only limit leave both plan percentages intact through heartbeat. |
| `process` | `unconfirmed_acp` and the synthetic ACP peer | A failed model or effort confirmation receives no prompt. The next peer acquires the previous process's exclusive fixture lock, resumes the same ID, and accepts only confirmed settings. |
| `process`, `unit` | `changing_acp`, `pi_exit`, `acp_model.blood`, `pi_continuity_tests.blood` | A new effort and new model each retire the ACP process, while unchanged settings reuse its PID. A Pi process exits after accepting its prompt and the next receives the same session argument. The unit test checks the numeric exit code separately. |
| `providers` | `tests/providers/replay.py` | Synthetic delayed resume and stale session updates, grouped legacy choices, quoted notices, duplicate tool updates, response truncation, manual compaction, unread steer handoff and a separate Gateway error frame. |
| `process` | `compact_session`, `compact_codex` | Three-turn Claude and Pi fixtures check saved IDs, actual process counts, diagnostic, separate summary usage, and the negotiated session marker on only the compacted turn. A fourth Codex turn checks persistence after a refused compaction. |
| `process` | `launch_windows`, `context_headroom` | The peer verifies the configured window, restarts after a change, and reuses equal limits. Pi checks both local configuration files. Claude sends only total result usage on this trace, so shortening requires accounting for its preceding result. |
| `process` | `tests/providers/goals.py` | The Claude peer now receives a native goal and ordinary task on one pipe with distinct UUIDs, restoring the ordered-write mapping. Codex starts once under a managed refusal. Additional cases cover obsolete goal controls, unavailable checks, native continuation, a legacy peer and waiting for review. |
| `process` | `tests/providers/continuation.py` | A primary Claude session survives a capacity failure after a message, a missing session and a different session ID. A Pi fallback to ACP performs a tool then gets a 429 busy model response. Continuation requires both negotiated features for the side session. A second 429 preserves its binding until an exact resume finishes. |
| `unit`, `process` | `src/providers/goal_tests.blood`, `src/providers/goal_scope.blood`, `tests/providers/goals.py` | Budget isolation, human reset, duplicate judge records, 30 and 100 continuation caps, control changes during a turn, failed lookups and missing native decisions. The synthetic peers require an interrupt before clearing. |
| `unit` | `src/catalog/continuity.blood`, `src/providers/context_limits.blood` | Default and explicit settings, prompt contribution to headroom, Pi reserve bounds and RPC timeout. |
| `botcontext` | `tests/providers/context.py`, `fallback_choices` | Synthetic grants, independent profiles, held logins, per-hop effort and compaction, attempted slots, Gateway priority and model overrides. |
| `botcontext` | `tests/providers/context.py`, `prompt_boundaries` | Quoted page fields, empty references, finance omission, recovery prompts and the history cursor with restricted audience. |
| `unit`, `botcontext` | `src/catalog/readiness.blood` and `tests/providers/context.py`, `readiness_boundaries` | A subscription covers a missing or rejected host login. A rejected login retains its preflight status and maps to failed on the bot wire row. Pi grants, Gateway, Antigravity sign-in and model-list gates are checked separately. |
| `pinned` | Hosted offline comparison | The inventory already selects the pinned step for the two recording groups. The map now names that same step. Synthetic mutation tests remain independent. |

The fork assertion exposed a real accounting error. Ephemeral forks could not read their parent's starting balance. The runner now reads a validated parent without clearing its balance or saving the branch. The starting balance comes from an earlier confirmed result in this runner. Importing provider transcript files from an existing installation remains outside this evidence.

Assertions for real commands are tracked in [real provider commands](real-providers.md). None is mapped here until its hosted job passes.

## Withdrawn mappings

Names are the pinned reference test names. Each row describes why this audit leaves the test partial. This list covers previously mapped cases only. The full inventory also tracks tests without an earlier mapping.

### `src/hosts/antigravity.rs`

| Reference test | Evidence still needed |
| --- | --- |
| `a_turn_cut_short_fails_and_a_tool_seen_only_in_an_update_still_ran` | The unit observes a completion-only tool and the output-token limit. Additional stop reasons and tool details still need matching assertions. |
| `a_prompt_agy_goes_silent_on_fails_and_its_process_goes` | Simulated silence requests termination. No process exit is observed at the watchdog deadline. |

### `src/hosts/claude.rs`

| Reference test | Evidence still needed |
| --- | --- |
| `a_kept_claude_that_never_echoes_the_message_fails_the_turn_in_time_and_goes` | The simulated echo deadline requests termination. Child exit and non-reuse after the timeout need a process test. |
| `a_kept_claude_that_names_another_session_fails_the_turn_and_goes` | The protocol rejects a different session and requests termination. Child exit is unobserved. |
| `a_step_a_steer_cut_short_keeps_the_tokens_its_stream_reported` | Abrupt exit preserves one stream. A zero-usage intermediate result followed by a separate steered request is a different path. |
| `a_stop_asks_claude_to_interrupt_and_the_turn_ends_on_its_answer` | The synthetic peer exits before a separate interrupt acknowledgement and final result. Signal absence needs a process assertion. |
| `a_stop_claude_does_not_answer_closes_and_kills_it_after_the_grace` | A simulated grace deadline emits close and termination instructions. Delivery and child exit are unobserved. |
| `only_claudes_own_notice_is_a_limit` | Ordinary prose and a structured refusal are covered. Identical quota wording across synthetic and model replies remains untested. |

### `src/hosts/codex.rs`

| Reference test | Evidence still needed |
| --- | --- |
| `company_skills_are_a_root_of_the_runners_own_never_codex_home` | The staged root is checked. No sentinel in an existing synthetic Codex home establishes that it remains untouched. |
| `a_per_model_codex_limit_does_not_hold_the_plan` | The negotiated heartbeat keeps both plan percentages after a full model-only window. A separate assertion on the login hold is missing. |

### `src/harness_tools.rs`

| Reference test | Evidence still needed |
| --- | --- |
| `a_host_without_a_rust_adapter_is_refused` | Unknown IDs resolve to null. A bad adapter declaration within an otherwise valid manifest is a separate case. |
| `shipped_manifests_parse_and_claim_once` | Four compiled manifests are queried. Parsing, duplicate claims, install paths and the remaining manifest fields are untested here. |
| `versions_compare_by_numbers` | Release thresholds are checked. Empty, date-suffixed and unequal-width components need direct comparison assertions. |
| `only_antigravity_is_installed_read_only` | Only Antigravity advertises read-only installation. A malformed read-only declaration is untested. |
| `a_refused_login_reads_failed_on_the_harness_row_and_rejected_only_on_the_runtime` | A bot sign-in and runtime summary are asserted. The reference also checks the independent harness row. |
| `a_daily_update_skips_a_known_broken_release_and_says_why` | A simulated update is declined. Managed version retention, daily scheduling and diagnostic text need assertions. |
| `an_installed_release_below_the_minimum_or_known_broken_is_reported` | Compatibility categories alone do not check the installed path, state and human-readable cause. |

### `src/fallback.rs`

| Reference test | Evidence still needed |
| --- | --- |
| `a_configured_fallback_its_runtime_refused_for_this_bot_is_not_taken` | An explicitly rejected candidate is skipped. The isolation of one bot's refusal from another bot is untested here. |
| `a_named_model_on_the_limited_primary_login_does_not_hide_the_next_company_provider` | The same-primary candidate falls through, but the different-login and key-backed exceptions still need assertions. |
| `the_default_keeps_an_explicit_fallback_honours_off_and_skips_the_primary` | Default, disabled and blocked selection are covered. Exact diagnostics, advice and hold wording are missing. |
| `a_hop_that_hits_its_limit_too_moves_on_to_the_next_row_it_has_not_tried` | Selection advances through the unused slots. The follow-up reason and diagnostic text are missing. |
| `a_fallback_replays_the_newest_messages_that_fit_oldest_first_with_its_own_replies` | Recent own replies, ordering and restricted history are checked. Moved history, empty replay and clipping need direct checks. |

### `src/prompt.rs`

| Reference test | Evidence still needed |
| --- | --- |
| `task_context_is_bounded_metadata_for_twenty_sources` | Counts and body exclusion are checked. The reference also bounds characters, lines and command guidance. |
| `a_resumed_thread_sees_what_was_posted_in_its_name_outside_its_turns` | The morning-report exception is exercised. Other author and automation exceptions remain unverified. |
| `the_servers_word_on_which_own_messages_this_session_wrote_decides` | Same-session flags are exercised. Deferred content and the alternate attribution cases lack direct checks. |
| `make_page_prompt_uses_normal_rights_and_request_scratch` | Scratch directory and requester rights are exercised. The page-specific learning and privacy matrix is incomplete. |
| `resumed_task_models_receive_the_current_checkpoint_without_changing_bot_lane_prompts` | One resumed checkpoint and one ordinary lane are compared. Check-task identity, timestamps and missing checkpoints are untested. |
| `a_turn_reports_each_notes_list_as_given_held_or_retracted` | Prompt insertion, omission and retraction are exercised. The reported notes metadata and command/control exceptions are missing. |
| `a_resumed_thread_that_holds_its_standing_lines_and_task_gets_one_line_for_each` | The shortened turn omits prior task and policy text. The full restoration payload, ordering and exact retained fields remain unverified. |
| `the_run_header_is_this_turns_own_and_a_resumed_thread_keeps_its_cached_prefix` | A fresh run header is checked on the shortened turn. Cached prefix equality and separation of restoration text need assertions. |
| `a_change_to_the_standing_lines_agent_md_or_the_task_sends_that_part_again` | Policy and task change together. Independent policy, instructions-file and task edits need separate tests. |
| `this_turns_own_lines_are_never_taken_for_standing_ones` | The history and run footer change, but only a subset of the expected dynamic fields is asserted. |
| `every_turn_is_told_to_act_on_reversible_steps` | Ordinary human chat has reversible-action guidance. Other turn categories are unverified. |
| `a_message_from_goals_tells_the_owner_to_propose_a_card` | The human Goals hint appears but the other page and sender combinations are incomplete. |
| `every_goals_message_from_a_person_gets_the_card_hint_and_a_bots_does_not` | One person and one bot are checked. Additional Goals message forms and the approval language need assertions. |
| `the_assistant_gets_only_a_one_line_page_pointer` | The assistant sees the page once. The full set of assistant-only omissions and other page contexts remains untested. |
| `a_persons_ask_is_filed_for_them_from_their_message_and_a_bots_is_not` | Human and bot attribution are exercised. Additional sender classes and prohibition text remain unverified. |
| `a_chat_turn_carries_what_its_bot_learned_and_the_company_layer_only_in_the_owners_chat` | Owner and guest differ. Empty preferences and absent learning need direct assertions. |
| `a_stateless_bot_is_told_to_keep_no_memory_and_is_pointed_at_neither_memory_nor_state` | The stateless rule and memory-path exclusion are checked. The complete memory, state and commit guidance matrix is incomplete. |
| `a_turn_carries_its_own_facts_and_leaves_how_to_work_to_agents_md` | Harness-specific instructions are checked. The full run facts and rule exclusions need assertions. |
| `cloud_machine_turns_get_standing_environment_guidance_once_per_session` | One systemd configuration is covered. Reuse, sandbox permissions and page exclusions are missing. |

### `src/continuity.rs`

| Reference test | Evidence still needed |
| --- | --- |
| `only_a_session_that_left_one_behind_gets_the_new_session_note` | A replacement gets a notice. Reason-specific guidance and the other suppressed cases need assertions. |

### `src/execute/tests.rs`

| Reference test | Evidence still needed |
| --- | --- |
| `a_codex_capacity_continuation_never_replaces_a_missing_or_refused_thread` | The missing, different and refused cases check interruption and saved state. The preceding capacity retry sequence still needs a matching assertion. |
| `a_fallback_hop_leaves_the_primarys_saved_session_for_its_next_turn` | The primary and fallback records coexist. A later ordinary turn must still demonstrate actual primary reuse. |
| `codex_voice_streams_interrupts_and_resumes_the_call` | The call handles an interruption and multiple utterances. A separate restart and resumed call still need verification. |
| `a_resumed_session_found_missing_restarts_with_a_new_sessions_whole_prompt` | A missing Codex thread is exercised. The reference follows Claude through an additional restored turn and the next shortened prompt on its original ID. |
| `a_replacement_prompt_is_a_new_sessions_whole_prompt_whatever_the_thread_was_told` | The synthetic process gets the standing policy, checkpoint and recent history. The full prefix comparison, timestamp and exact restored-message framing still need assertions. |

### `src/hosts/replay.rs`

| Reference test | Evidence still needed |
| --- | --- |
| `a_frame_matches_with_wildcards_only` | Synthetic mutation checks cover initializer and ordering differences. Direct wildcard matcher semantics need separate cases. |

### `src/readiness.rs`

| Reference test | Evidence still needed |
| --- | --- |
| `a_bot_yaml_from_before_antigravity_had_its_own_runtime_is_no_drift_but_other_changes_are` | One legacy mapping and a changed name are tested. Other differing model and harness declarations are unverified. |
| `a_row_says_the_commit_its_checkout_is_on_and_whether_its_branch_has_an_upstream` | Supplied revision and publication flags flow through. Discovering a commit and upstream from the checkout needs separate evidence. |
