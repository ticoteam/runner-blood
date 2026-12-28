# Managed MCP fixture

Reference revision `c4cf6bd11319fd042c6d2156ad8bdc991ba35327`. The
supported transports come from the harness manifest, which is consulted
again for each fallback. `execute/launch.rs::mcp_servers` calls
`perbot.rs::mcp_for_run` for a turn and a replacement host. The latter
filters both sources by transport before merging connections.

## Inputs and selection

The managed fixture uses `attempt.fixture_mcp.tools` for declarations and
`attempt.fixture_mcp.mcp_servers` for grants. Both are input data from the
private loopback hub. A declaration has `service`, an optional `env` and an
`mcp` object. A grant has `name`, `env` and the endpoint fields at its top
level. These endpoints use only `https://fixture.invalid/` with one of
`mcp`, `tools`, `docs`, `extra` or `sse` as the path. No request goes to
any MCP endpoint.

`src/services/mcp_launch.blood` passes only the active generated
`FIXTURE_*` markers from `fixture_grants` to `src/services/mcp.blood`.
The host ignores supplied values. A placeholder must name the entry's own
variable. A declaration requires its variable only when a header uses it. Tools requiring unavailable grants, unsupported transports,
unknown endpoint properties, commands or arbitrary literal header values
are omitted. Pages receive no fixture tools. The fixture bounds each source
to 32 entries and the rendered mapping to 32 KiB.

Supported declarations precede granted servers. The first entry for each
URL and variable pair wins. Different variables at one address remain
separate. Naming reserves `tico` and suffixes collisions with `_2`, `_3`
and so on. Unsafe name characters become underscores.
The optional `proxied_tools` list and grants marked `proxied` use the
synthetic `/api/v2/tool-proxy/` prefix. Identity uses the upstream address
and variable even after rewriting. Codex `codex_stubs` reserve disabled
table names and force conflicting bot entries under a separate name.
There is one fixture origin. No real relay is contacted.
The final mapping participates in the process pool fingerprint.
Changing only the selection therefore changes the child allocation.

## Provider behavior

| Harness | Pin | Managed child observation in `tests/mcp_launch.py` |
| --- | --- | --- |
| Claude Code | `hosts/claude.rs` and `mcp.rs::claude_config` | HTTP and SSE declarations appear in `--mcp-config` with `--strict-mcp-config`. Headers retain variable placeholders. |
| Codex | `hosts/codex.rs` and `mcp.rs::codex_config` | The thread request carries HTTP servers under `config.mcp_servers`, with bearer and custom header variable names. An unsupported SSE entry leaves room for a matching HTTP grant. |
| Pi | `hosts/pi.rs::mcp_json` | HTTP servers use deferred exposure in `mcp.json` under a private content-addressed agent directory. A subsequent turn with no servers has its own directory without that file. |
| Antigravity | `mcp.rs::supported` and `perbot.rs::mcp_for_run` | The pinned manifest lists no supported transports. The peer checks `mcpServers: []` on direct and Codex fallback sessions. The standalone ACP formatter in `tests/services.py` exercises serialization only. |

`tests/mcp_launch.py` copies itself as `fake-provider` to the temporary
fixture. Each child checks its directory and synthetic marker, the exact
environment grants, and its provider's entire server mapping before
returning a fixed answer. The child records the harness and attempt id.
A second turn on each supported harness retains its grants while losing
all server declarations. The test checks both launches and verifies
temporary-directory removal.

## Evidence limits

The fixture exercises portions of `mcp.rs` tests
`servers_for_a_run_need_their_granted_variable_and_each_harness_takes_its_transports`,
`granted_servers_never_share_a_name_nor_take_ticos_own` and
`codex_reads_env_headers_itself_and_resolves_the_rest`.
[f57468b](https://github.com/ticoteam/runner-blood/actions/runs/52353968226/job/161928525166) passed exact omission diagnostics for all four harnesses and a Codex to Antigravity fallback. Rejected grants produced one set of runner log messages, while transport incompatibilities were reported per harness in turn events. The fixture checked that a refused header value never appeared. Readiness warnings, arbitrary safe header expansion, repository settings and reasons for oversized selections remain partial. No bot manifest discovery, operator files,
credential retrieval, actual hub MCP server, live tool calls, reachability
or vendor process is involved. Hosted verification runs
`python3 tests/mcp_launch.py RUNNER`.

## Leased Antigravity team tool

[The managed stdio case](https://github.com/ticoteam/runner-blood/actions/runs/52371498749) passed on Ubuntu x64, Ubuntu ARM and macOS ARM, including the macOS executable path correction. With `synthetic.team_tool` enabled, the fake peer starts the runner's stdio tool process. It lists and invokes `tico_team_show` through an inherited read-only anonymous descriptor and the local hub. The same process observes the first attempt, a blank parked marker and the second attempt. Unsupported methods, invalid filters and a parked call must fail without forwarding the request. This is one synthetic tool. It does not establish support for arbitrary tools, accounts or a live Tico service. The overall macOS job at this revision separately failed the rewrite queue deadline.
