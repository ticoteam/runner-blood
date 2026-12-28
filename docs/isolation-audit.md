# Isolation follow-up, 2026-12-28

The [lifecycle review](lifecycle-audit.md) identified five incomplete checks
in these areas. The table maps those checks and additional cases from the
[pinned source](https://github.com/ticoteam/tico/tree/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/src)
to `tests/isolation.py`. Each scenario runs the development runner in its own
temporary workspace. Hosted execution on the measured revision determines
the result.

| Reference case | New observations |
| --- | --- |
| `cloud_machine.rs` · `the_marker_base_writes_names_this_runners_user` | `cloud` checks that the same marker with a root path and no user accepts the default user and rejects another user. |
| `isolation.rs` · `off_without_a_bot_uid_and_for_the_supervisor_itself` | `ownership` and `identities` test missing, malformed, supervisor, zero and out-of-range IDs. An absent or empty group inherits the user. An explicit zero survives. The full launch prefix is checked. Additional checkout groups appear in sorted order for one lease, survive a refused release, stay absent on a sibling and clear on revocation or successful release. |
| `sandbox.rs` · `the_runner_exits_only_after_an_unbroken_idle_time` | `sandbox` checks disabled timers at zero and 99,999 seconds, busy reset, settling at the deadline and exit on the next idle observation. It also checks restart code boundaries, symlink rejection and exact browser flag tokens. |
| `turn_limits.rs` · `the_scope_is_named_for_the_attempt_and_the_harness_pid` | `limits` observes PID-only naming, cleaned attempt IDs, accepted stems and invalid overrides. |
| `turn_limits.rs` · `v2_job_verifies_parent_slice_and_fails_closed` | `limits` checks an 8 GiB ceiling, wrong units and slices, absent and open limits and nonzero swap. `job_scopes` checks a UUID and the 40-character limit, invalid memory and stems, failed manager replies and a successful reply with unchanged membership. A mandatory job gets 125 on failed placement. The optional job may proceed. Invalid wrapper arguments get 2 before a request is built. |
| `a_reused_process_is_looked_up_by_the_scope_it_was_started_in` | `memory_failures` tests an exact retained launch scope, an unrelated PID in the same earlier turn, similar attempt IDs, a service, a missing launch identity and a missing PID. |
| `the_scope_asks_systemd_for_the_limits_bound_to_the_runner` | `wrappers` compares the entire proposed manager request with and without a CPU quota and with an optional parent slice. |
| `the_wrapper_runs_the_harness_after_its_own_arguments` | `wrappers` checks both argument layouts, absent commands, malformed arguments and the decision to continue after failed placement. |
| `a_kill_at_the_limit_is_read_from_the_cgroup` | `memory_failures` checks service membership, the exact kill counter, unrelated counters and the 9.6 GB diagnostic on a matching scope. |

## Boundaries

The isolation driver describes launch arguments, ownership and scope decisions
as JSON. It uses injected manager outcomes, membership lines and limit values.
It never invokes a manager, switches identities, starts a browser or runs a
supplied command. The tests do not demonstrate real privilege changes, umask
inheritance, safe adoption across filesystem races, process movement, live
cgroup enforcement, failed-unit cleanup, or an actual out-of-memory kill.
The wrapper tests use fixture sizes and a synthetic bus address. They leave
OS probing, startup caching, retries and the final process replacement
unmeasured. The synthetic idle clock does not establish supervisor behavior.
