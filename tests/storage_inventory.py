"""Hosted-only inventory of the pinned reference. Never execute its code."""
import argparse
from collections import Counter
import csv
import os
import json
from pathlib import Path
import re
import subprocess

PIN = "975f3542995bfadd5a729e461fe0a5568e2b037e"
STEPS = {
    "initial_history": "tests/initial_history.py",
    "task_pushes": "tests/task_pushes.py",
    "cleanup_overlap": "tests/cleanup_overlap.py",
    "agy_cold": "tests/agy_cold.py",
    "departed_handoff": "tests/departed_handoff.py",
    "reopen_folder": "tests/reopen_folder.py",
    "checkout_locked": "tests/checkout_locked.py",
    "reap_watch": "tests/reap_watch.py",
    "agy_tools": "tests/agy_tools.py",
    "tool_dispatch": "tests/tool_dispatch.py",
    "provider_state_parity": "tests/provider_state_parity.py",
    "merge_tree_recovery": "tests/merge_tree_recovery.py",
    "services_teardown": "tests/services_teardown.py",
    "wip_cleanup_parity": "tests/wip_cleanup_parity.py",
    "cli_manifest_parity": "tests/cli_manifest_parity.py",
    "fallback_history": "tests/fallback_history.py",
    "agy_wake": "tests/agy_wake.py",
    "agy_commit": "tests/agy_commit.py",
    "agy_cancel": "tests/agy_cancel.py",
    "keeper_process": "tests/keeper_process.py",
    "agy_identity": "tests/agy_identity.py",
    "gather": "tests/gather.py",
    "browser_files": "tests/browser_files.py",
    "agy_usage": "tests/agy_usage.py",
    "fallback_selection": "tests/fallback_selection.py",
    "browser": "tests/browser.py",
    "mcp_launch": "tests/mcp_launch.py",
    "receipt_changes": "tests/receipt_changes.py",
    "harness_live": "tests/harness_live.py",
    "codex_retry": "tests/codex_retry.py",
    "company_skills": "tests/company_skills.py",
    "model_endpoint": "tests/model_endpoint.py",
    "browser_keys": "tests/browser_keys.py",
    "capture_limits": "tests/capture_limits.py",
    "pi_lifecycle": "tests/pi_lifecycle.py",
    "browser_endpoint": "tests/browser_endpoint.py",
    "replay_controls": "tests/replay_controls.py",
    "session_copies": "tests/session_copies.py",
    "codex_login": "tests/codex_login.py",
    "events_catchup": "tests/events_catchup.py",
    "lane_priority": "tests/lane_priority.py",
    "plan_rotation": "tests/plan_rotation.py",
    "claude_login": "tests/claude_login.py",
    "agy_plan": "tests/agy_plan.py",
    "low_sessions": "tests/low_sessions.py",
    "events_reconnect": "tests/events_reconnect.py",
    "departed_managed": "tests/departed_managed.py",
    "reclaim": "tests/reclaim.py",
    "departed_data": "tests/departed_data.py",
    "departed": "tests/departed.py",
    "capacity_resume": "tests/capacity_resume.py",
    "merge_keep": "tests/merge_keep.py",
    "release_session": "tests/release_session.py",
    "codex_resume": "tests/codex_resume.py",
    "session_save": "tests/session_save.py",
    "side_session": "tests/side_session.py",
    "agent_rules": "tests/agent_rules.py",
    "codex_kept": "tests/codex_kept.py",
    "preparation": "tests/preparation.py",
    "fallbackguard": "tests/fallback_guard.py",
    "receipt": "tests/receipt.py",
    "returned": "tests/returned.py",
    "perf": "tests/perf.py",
    "acperrors": "tests/acp_errors.py",
    "drainpoll": "tests/drain_poll.py",
    "floor": "tests/heartbeat_floor.py",
    "claudeprogress": "tests/claude_progress.py",
    "codexcontext": "tests/codex_context.py",
    "replylinks": "tests/reply_links.py",
    "sessions": "tests/sessions.py",
    "leaseoutput": "tests/lease_output.py",
    "turnpoll": "tests/turn_poll.py",
    "notes": "tests/notes.py",
    "cutoff": "tests/cutoff.py",
    "wire": "tests/wire_contract.py",
    "trust": "tests/trust.py",
    "full_transport_auth": "tests/full_transport_auth.py",
    "full_e2e_real_mode": "tests/full_e2e_real_mode.py",
    "pinned": "tests/providers/pinned.py",
    "botcontext": "tests/providers/context.py",
    "skills": "tests/providers/skills.py",
    "admission": "tests/admission.py",
    "bridge": "tests/bridge.py",
    "voice": "tests/providers/voice.py",
    "isolation": "tests/isolation.py",
    "accounts": "tests/accounts.py",
    "unit": "inline Blood tests in src/",
    "storage": "tests/storage.py",
    "lifecycle": "tests/lifecycle.py",
    "models": "verification/check.py",
    "providers": "tests/providers/",
    "integration": "synthetic hub integration",
    "commands": "tests/commands.py",
    "process": "tests/providers/process.py",
    "services": "tests/services.py",
    "maintenance": "tests/maintenance.py",
    "fallback": "tests/providers/fallback.py",
    "jobs": "tests/jobs.py",
    "catalog": "tests/catalog.py",
    "worktrees": "tests/worktrees.py",
    "benchmark": "tests/storage_benchmark.py",
}
# These cases have a specific behavioral assertion in the replacement suite.
# A matching module or fixture path alone must never mark a test verified.
CASES = {
    "src/tls.rs": {
        "no_system_store_falls_back_to_the_bundled_list": ("trust", "A missing OS store selects the test bundle, while a bad chain never triggers fallback"),
    },
    "src/config.rs": {
        "an_old_setups_four_turns_become_auto_once_and_a_chosen_number_stays": ("commands", "config migrate, then explicit four"),
        "unknown_keys_survive_a_round_trip_and_the_file_stays_private": ("commands", "preserve sentinel and mode 0600"),
        "a_config_of_zero_turns_at_once_stays_a_pause_and_is_never_the_machines_capacity": ("commands", "owner pause and machine capacity"),
    },
    "src/commands.rs": {
        "doctor_reports_the_summarized_keys_and_a_bot_that_is_not_ready": ("commands", "doctor unsupported harness and repository report"),
    },
    "src/screen.rs": {
        "the_lock_is_off_unless_turned_on_and_the_environment_wins": ("commands", "screen status and synthetic override"),
        "a_cloud_machine_has_its_screen_on_unless_its_owner_chose_otherwise": ("commands", "cloud default and explicit off"),
    },
    "src/state.rs": {
        "recovery_keeps_a_result_saved_after_the_listing": ("unit", "a late result survives another connection"),
        "a_batch_that_fails_takes_every_row_in_it": ("unit", "write reservation rolls back a broken batch"),
        "a_clear_made_before_the_first_turn_on_this_runner_still_starts_a_new_thread": ("unit", "epoch clears primary and side sessions"),
        "a_state_file_from_a_runner_that_counted_session_sizes_still_opens_and_keeps_its_sessions": ("storage", "legacy thread and size rows"),
        "python_reads_what_rust_wrote": ("storage", "Python reads Blood WAL, completion, sessions and all 14 tables"),
    },
    "src/upload_pace.rs": {
        "a_failed_upload_is_tried_again_a_second_later_even_for_a_control_event": ("unit", "a failed upload keeps its rows"),
        "ac5_waiting_deltas_go_at_the_maximum_age_or_the_byte_limit_or_a_full_upload": ("unit", "delta thresholds"),
        "one_turn_with_fast_uploads_keeps_the_50_ms_window_and_load_widens_it_within_bounds": ("unit", "active stream count and latency"),
    },
}
MODELS = {
    "src/hosts/codex/tests/fv_trace.rs": "CodexReleaseHost",
    "src/follow/tests/fv_trace.rs": "RunnerUpdateDrain",
}
MAPPING = [
    ("harnesses/antigravity-install-v1[.]sh$", "src/catalog/agy_archive.blood", "unit", "synthetic platform, digest and member declarations only, no archive extraction or installation"),
    ("[.]gitignore$", ".gitignore", "", "Blood build output directories replace Cargo target"),
    ("tests/fixtures/model-exit-(ca|server)[.]pem$", "tests/trust.py", "trust", "ephemeral loopback TLS identities, model exit route unverified"),
    ("src/tls", "src/trust.blood", "trust", "temporary trusted roots and loopback HTTPS, OS store detection simulated"),
    ("tests/fixtures/(REPLAY|replay_proxy)", "tests/providers/replay.py", "providers", "regenerated synthetic fixtures only"),
    ("tests/fixtures/held_fallback", "src/catalog/held.blood", "fallback", "synthetic unstarted hold trace"),
    ("tests/fixtures/recovery-shell", "src/delivery.blood", "integration", "recovery on synthetic rows, exact fixture untested"),
    ("src/testdata/prompt", "src/catalog/prompt.blood", "catalog", "independent prompt checks, no snapshot equivalence"),
    ("src/(env|op|warm)", "src/environment.blood", "integration", "fake provider launch and revocable markers, simulated grants and reference resolution"),
    ("src/credential_imports", "src/maintenance/service.blood", "maintenance", "synthetic name-only migration over loopback"),
    ("src/declared_access", "src/catalog/access.blood", "catalog", "declared tools and mail metadata"),
    ("src/util", "src/commands/record.blood", "commands", "diagnostic events and timing subset"),
    ("src/temp_names", "src/host.c", "integration", "owned temporary leases use independent names"),
    ("src/(cloud_machine|searches)", "src/isolation", "isolation", "guarded ownership markers and synthetic process samples"),
    ("src/(fetchrepo|backlog|placement)", "src/worktrees", "worktrees", "local Git and generation fencing, no external endpoints"),
    ("src/perbot", "src/services/perbot.blood", "services", "synthetic per-bot service state"),
    ("src/(idle_load|panics)", "src/maintenance/health.blood", "maintenance", "injected samples and fault locations"),
    ("src/model_subscriptions", "src/accounts/homes.blood", "accounts", "synthetic home revisions, no credential values"),
    ("src/(credential_migration|device_id)", "src/commands", "commands", "fixture-only device digest and metadata migration"),
    ("src/capture", "src/capture.blood", "bridge", "bounded, opt-in synthetic frame capture"),
    ("src/bot_files", "src/catalog/bot_files.blood", "botcontext", "temporary guarded Markdown files"),
    ("src/mail_retire", "src/maintenance/mail.blood", "maintenance", "guarded retirement and operator exclusions, real-mode startup pass in src/storage/mail_retire.blood"),
    ("src/instructions", "src/maintenance/instructions.blood", "maintenance", "bounded heartbeat, fixture standing sections"),
    ("src/(product_files|playbook|source_resume)", "src/catalog", "botcontext", "guarded fixture files, ranking and source session validation"),
    ("src/(job_repo|job_probes|inbox_rewrites|afterwatch)", "src/jobs", "jobs", "synthetic Git jobs and owned child watchers"),
    ("src/(isolation|turn_sweep|turn_users|sandbox|turn_limits)", "src/isolation", "isolation", "logical identity and cgroup policy, live limits only on owned test children"),
    ("src/lanes", "src/negotiation.blood", "admission", "subset of capability and heartbeat fallbacks"),
    ("src/claude_login", "src/accounts", "accounts", "synthetic identities, no interactive vendor flow"),
    ("src/company_skills", "src/catalog/skills.blood", "skills", "loopback bundles, receipts and staging"),
    ("src/redact", "src/maintenance/diagnostics.blood", "maintenance", "bounded diagnostic filters"),
    ("src/goals", "src/providers/goals.blood", "process", "synthetic goal commands and task revision"),
    ("src/lines", "src/turn.blood", "integration", "stream and partial frame assembly"),
    ("src/perf", "src/commands/record.blood", "commands", "synthetic flight recorder timings"),
    ("src/regular_file", "src/host.c", "unit", "guarded fixtures only"),
    ("src/(accounts|agy_usage|signin|codex_plans|subscription_refresh|login_tests)", "src/accounts", "accounts", "synthetic account metadata only"),
    ("src/(browser|mcp|gateway_relay|tool_relay|model_exit|relays)", "src/services", "services", "synthetic service contracts only"),
    ("src/(disk_clean|session_sizes|files_publish|run_diagnostics)", "src/maintenance", "maintenance", "guarded synthetic maintenance and publication"),
    ("src/(safegit|repo_safety|repositories|fetch_fresh|watchers)", "src/worktrees", "worktrees", "local synthetic Git operations"),
    ("src/events", "src/events.blood", "integration", "loopback SSE and polling"),

    ("src/(jobs|sidejobs)", "src/jobs", "jobs", "synthetic supervisor and side jobs, archive and isolation gaps"),
    ("src/(manifest|harness_tools|readiness|signin|fallback|prompt)|harnesses/.*[.]toml", "src/catalog", "catalog", "synthetic manifest, readiness, fallback and prompts, no executable probes"),
    ("src/state|src/run_diagnostics|src/sessions|src/session_sizes", "src/storage", "unit", "storage and session primitives, upstream integration incomplete"),
    ("src/upload_pace/streamed", "src/pace/benchmark.blood", "benchmark", "shape check only, measured loopback HTTP results separately in docs"),
    ("src/upload_pace", "src/pace/queue.blood", "unit", "monotonic scheduler and retry decisions"),
    ("src/(config|profiles|screen|flight|gitcred|login|commands|readiness)", "src/commands", "commands", "guarded local command subset with synthetic profiles and tools"),
    ("src/(lease|keeper|follow|drain|fv_trace|reap)", "src/lifecycle", "lifecycle", "state machines with simulated leases and update endpoints"),
    ("src/(hosts|execute/stream)|tests/fixtures/(codex|claude|pi|antigravity)", "src/providers", "providers", "provider protocol subset, fixture equivalence pending"),
    ("src/(worktrees|gitrun|gitlocks|gittests|checkout_groups)", "src/worktrees", "worktrees", "synthetic Git and worktree subset"),
    ("src/(client|runner|wire|events|drive|config|main|commands|lock|execute|cli_contract|cli_compat|jobs|continuity)", "src", "integration", "development CLI and loopback protocol subset"),
    ("Cargo|build.rs", "package.blood", "", "native toolchain and manifest differ"),
]
GAPS = [
    ("src/(signin|login|credential|accounts|device_id|claude_login)", "live accounts and credentials excluded, synthetic equivalence unverified"),
    ("src/(isolation|sandbox|perbot|turn_users|cloud_machine|tls)", "platform or isolation behavior unverified"),
    ("src/(browser|screen|capture|mcp|tool_relay|gateway_relay|relays)", "optional integration unverified"),
    ("src/(sidejobs|afterwatch|files_publish|company_skills|product_files)", "side job or external helper unverified"),
    ("harnesses/", "provider manifest, installation or version pin unverified"),
]


def source_map(path):
    if path in MODELS:
        return "src/lifecycle/trace.blood", "models", "deterministic trace boundaries only"
    for pattern, impl, step, note in MAPPING:
        if re.match(pattern, path) and Path(impl).exists():
            return impl, step, note
    for pattern, note in GAPS:
        if re.match(pattern, path):
            return "", "", note
    return "", "", "no established counterpart"


# Mask strings and comments without losing line offsets. Rust attributes can
# span lines and ignored tests can have several attributes in either order.
LEXEME = re.compile(
    r'//[^\n]*|/\*.*?\*/|(?:b|c)?r(?P<hash>#{0,255})".*?"(?P=hash)'
    r'|"(?:[^"\\]|\\.)*"|\'(?:\\.|[^\\\n\'])\'', re.S
)
FUNCTION = re.compile(
    r'(?P<attrs>(?:#\s*\[[^]]*\]\s*)+)'
    r'(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:unsafe\s+)?fn\s+(?P<name>\w+)\s*\('
)
TEST = re.compile(r'#\s*\[\s*(?:[\w:]+::)?test\b')
IGNORE = re.compile(r'#\s*\[\s*ignore\b')


def cases(source):
    clean = LEXEME.sub(lambda m: re.sub(r"[^\n]", " ", m.group()), source)
    covered = set()
    for match in FUNCTION.finditer(clean):
        tags = list(TEST.finditer(match["attrs"]))
        if not tags:
            continue
        covered.update(match.start() + t.start() for t in tags)
        line = clean.count("\n", 0, match.start("name")) + 1
        yield match["name"], line, bool(IGNORE.search(match["attrs"]))
    # Preserve unresolved test attributes as explicit gaps, e.g. macros.
    for token in TEST.finditer(clean):
        if token.start() not in covered:
            yield "<unresolved>", clean.count("\n", 0, token.start()) + 1, False


def inventory(args):
    def git(*cmd):
        return subprocess.check_output(["git", "-C", args.checkout, *cmd])

    tree = git("ls-tree", "-r", "-z", "--name-only", PIN, "runner-rs")
    if not tree:
        raise ValueError("empty pinned reference tree")
    for raw in tree.split(b"\0"):
        if not raw:
            continue
        full = raw.decode("utf-8")
        path = full.removeprefix("runner-rs/")
        impl, step, gap = source_map(path)
        status = "partial" if impl else "missing"
        if path.startswith("tests/fixtures/") or "/testdata/" in path:
            kind = "fixture"
        elif path.endswith(".rs"):
            kind = "source"
        else:
            kind = "asset"
        yield [kind, path, "", "", "", status, impl, STEPS.get(step, ""),
               getattr(args, step, "unknown"), gap]
        if not path.endswith(".rs"):
            continue
        source = git("show", f"{PIN}:{full}").decode("utf-8")
        source_default = impl, step, gap
        for name, line, ignored in cases(source):
            # Case-specific evidence must not leak to later tests in the same file.
            impl, step, gap = source_default
            evidence = CASES.get(path, {}).get(name)
            if not evidence and path in MODELS and name.startswith("fv_trace_"):
                evidence = ("models", MODELS[path] + " observed schedule")
            if path == "src/hosts/replay.rs" and name.endswith("_matches_its_recording"):
                evidence = ("pinned", "Offline comparison of all ten recordings against normalized orders, frames and events")
            if path == "src/sessions.rs" and line == 4095:
                impl, step, gap = "src/maintenance/departed.blood", "departed", (
                    "12 and 11 parked across batches. See departed_managed for a real wake and reclaim for clean removal. "
                    "Retained drafts and unpublished work still occupy space")
            if path == "src/sessions.rs" and line in (4212, 4361, 4398, 4620):
                impl, step = "src/worktrees/session_copies.blood", "session_copies"
            if path == "src/sessions.rs" and line in (4483, 4507):
                impl, step = "src/admission.blood", "lane_priority"
            if path == "src/sessions.rs" and line in (4262, 4284):
                impl, step = "src/maintenance", "low_sessions"
            if path == "src/gittests.rs" and line == 4233:
                impl, step, gap = "src/worktrees/history.blood", "initial_history", (
                    "Managed tracked, local, detached and unborn branches with a fixed local peer. "
                    "Command-scoped upstream, simple branch names and serialized Git only")
            if path == "src/gittests.rs" and name == "a_turn_counts_only_its_own_tasks_pushes":
                impl, step, gap = "src/worktrees/pushes.blood", "task_pushes", (
                    "Managed claim, listing, sibling push, external fetch, cutoff and lost completion. "
                    "File-backed origin only. A configured upstream of another name is outside fixture policy")
            if path == "src/gittests.rs" and line in (5086, 5139, 5182, 5301, 5393):
                impl, step, gap = "src/worktrees/leftover.blood", "reopen_folder", (
                    "Managed pending restore with exact local retirement proof only. A broken Git pointer "
                    "still blocks the move. Files and links retain their original locations")
            if path == "src/gittests.rs" and line in (4989, 5772):
                impl, step, gap = "src/worktrees/handoff_restore.blood", "departed_handoff", (
                    "Managed fresh workspace, task and WIP ancestry, published heads and loose bytes. "
                    "Fixed local bare peer and session branch. Missing or divergent history requires review")
            if path == "src/gittests.rs" and line == 5564:
                impl, step, gap = "src/worktrees/session_add.blood", "worktrees", (
                    "Separate checkout_timeout.py in the hosted checkout job exercises interrupted registration, "
                    "preserved local and advanced tips, cleanup, retries and a retained edit. Generic interruption detail")
            if path == "src/disk_clean.rs" and line == 5349:
                impl, step, gap = "src/worktrees/departed_data.blood", "departed_data", (
                    "assignment recheck and late lock between separate review passes, recoverable parking only")
            candidate = evidence[0] if evidence else step
            outcome = getattr(args, candidate, "unknown")
            verified = evidence and not ignored and outcome == "success"
            state = "verified" if verified else status
            note = evidence[1] if evidence else f"{gap}, no assertion-level match established"
            if name == "<unresolved>":
                state, note = "missing", "test attribute requires manual classification"
            yield ["test", path, line, name, "ignored" if ignored else "declared", state,
                   impl, STEPS.get(candidate, ""), outcome, note]


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("checkout", type=Path, nargs="?")
    cli.add_argument("--check-links", action="store_true")
    cli.add_argument("--out", type=Path)
    for step in STEPS:
        cli.add_argument("--" + step, default="unknown")
    args = cli.parse_args()
    for path in sorted(Path("tests").rglob("*coverage.json")):
        for module, tests in json.loads(path.read_text()).items():
            for case, (step, explanation) in tests.items():
                if step not in STEPS or not explanation:
                    raise ValueError(f"Unrecognized evidence for {module} {case}")
                CASES.setdefault(module, {})[case] = (step, explanation)
    if args.check_links:
        workflow = Path(".github/workflows/verify.yml").read_text()
        ids = set(re.findall(r"^ +(?:- )?id: (\w+)$", workflow, re.MULTILINE))
        for step in STEPS:
            if step not in ids or f"--{step} '${{{{ steps.{step}.outcome }}}}'" not in workflow:
                raise ValueError(f"Missing verification result for {step}")
        print(f"Registered {len(STEPS)} evidence sources")
        return
    if args.checkout is None or args.out is None:
        cli.error("checkout and --out are required for the inventory")
    rows = list(inventory(args))
    totals = Counter((row[0], row[5]) for row in rows)
    if not any(kind == "test" for kind, _ in totals):
        raise ValueError("reference tests not found")
    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / "reference.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.writer(file, lineterminator="\n")
        writer.writerow(["kind", "reference", "line", "test", "attribute", "coverage",
                         "blood", "evidence", "step_outcome", "scope_or_gap"])
        writer.writerows(rows)
    run = os.getenv("GITHUB_RUN_ID", "unknown")
    sha = os.getenv("GITHUB_SHA", "unknown")
    notes = [
        "# Reference inventory",
        "",
        f"Blood revision `{sha}` from [run {run}](https://github.com/ticoteam/runner-blood/actions/runs/{run}).",
        f"Reference [runner-rs at {PIN[:10]}](https://github.com/ticoteam/tico/tree/{PIN}/runner-rs).",
        "",
        "| Kind | Verified | Partial | Missing |",
        "| --- | ---: | ---: | ---: |",
    ]
    for kind in ["source", "test", "fixture", "asset"]:
        counts = [str(totals[kind, key]) for key in ("verified", "partial", "missing")]
        notes.append(f"| {kind} | " + " | ".join(counts) + " |")
    ignored = sum(row[4] == "ignored" for row in rows)
    notes.extend(["", f"Includes {ignored} ignored test declarations.",
                  "Only individual behavioral assertions can be verified. A related suite's result alone cannot establish coverage.",
                  "Verified rows ran in the synthetic fixture. No row shows that a real computer does the same.",
                  "Missing counts only paths no mapping names, so zero does not mean that nothing is missing.",
                  "See docs/reference.md for interpretation and extraction limits."])
    text = "\n".join(notes) + "\n"
    (args.out / "reference-summary.md").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
