# Optional integrations in memory

`services` accepts JSON lines and returns a result per operation. Its Blood API has no environment, filesystem, network or process capabilities. Only the test driver launches the binary. No real browser, proxy, DNS query, model transport, credential or account participates. These fixtures do not advertise production readiness.

| Operation | Observable behavior | Hosted test in tests/services.py |
| --- | --- | --- |
| mcp | Deduplicate declarations before grants by URL and variable. Reserve the tico name and suffix collisions. Validate headers, missing grants, transport and fixture URLs. Produce provider-specific configuration | mcp |
| browser | Open up to eight profile sessions, expire at 15 minutes, handle form navigation, reject stale element IDs, mask synthetic fills and track clipboard occupancy | browser |
| relay | Restrict gateway and tool routes, model separation, grant lifecycle, pause and resume, bounded replies, rate limit reset, redirects and truncated responses | relay |
| exit | Consume one ticket per request, enforce simulated sharing and availability, browser port and public-address policy, model route and method checks | exits |

## Boundaries

The MCP fixture accepts symbolic variable names in `variables` and placeholder text in a tool's `mcp.headers`. It never accepts variable values. Supported endpoints are paths below `https://fixture.invalid/` and `http://127.0.0.1/`, parsed as strings only. Antigravity gets a fixed synthetic value, Codex uses environment references and Claude and Pi retain placeholders. Pi uses deferred exposure. Generic remote addresses, reachability polling, full secret-shape scanning and live tool discovery remain unverified.

Browser profiles use two in-memory pages, `fixture://form` and `fixture://result`. Read returns ephemeral IDs used by fill, type and click. The `secret` field is a boolean stand-in. Copy and fill store no supplied text. The driver supports back, key input, scrolling and close. Browser launch, real DOM isolation, CDP, graphics, clipboard integration, browser queues, screenshots, downloads and uploads remain unverified.

Relay calls consume chunk lengths and a synthetic status. They cannot receive or forward body bytes, headers or keys. Exit decisions use an injected address class. No proxy or tunnel exists. This tests the decision boundaries only. Real peer identity, IP classification, DNS, address pinning, TLS, request parsing, byte streaming, account policy, credential exchange and live network backpressure are unproved.

Run `python3 tests/services.py <binary>` on the hosted worker. See the centralized run records for actual outcomes and failures.

## Per-bot MCP selection

The `perbot` operation combines declared MCP tools with the run's grants. `held` contains symbolic variable names available for this run. The resolver checks authorization and transport support before deduplicating URL and variable pairs. If another declaration passes for the same pair, it suppresses the duplicate omission. The per-bot service test covers missing grants, unsupported transports and grants absent from the original declaration. This models selection only. No credentials are resolved and no MCP request is sent.

## CDP framing and synthetic screen sessions

The `cdp` operation has in-memory `call`, `bytes` and `close` verbs. Each call retains its wire ID for up to 120 seconds. The parser accepts NUL-separated fragments, delivers a known reply only once, skips events and unknown IDs, and drops a waiter on simulated send failure. At most 64 calls and one MiB of incomplete frame data are held. Methods are limited to two read requests and navigation to the two fixture pages. This is a bounded framing test without a browser transport.

`screen` takes `configure`, `reserve`, `release`, `report` and `session` operations. It uses synthetic holder records, a shared display from 99 through 120 or a checked override, and distinct per-turn displays from 121 through 199. Only a boolean true control field chooses the simulated control endpoint. Other values select view. The scheduler accepts a screen configuration in `fixture_screen` on a heartbeat, reserves a display for a `fixture_turn_display` attempt, reports active displays when supported, and removes the reservation on settlement. The service tests cover the lock policy, overrides, readiness and capacity. The bridge test checks a reservation through a live synthetic turn and its release during a drain. No real display, window manager, input device, VNC client, WebSocket, desktop image or host process participates.

## Burst recovery with the local Git fixture

The separate worktree CLI provides `burst-ready` and `burst-publish` for a managed synthetic repository. Both check the fixture marker, tracked fixture file, clean status, main branch and matching bare mirror. Readiness requires the commit to be reachable in the mirror itself. An explicit publication may fast-forward that mirror. Recovery only reads the checkout and never publishes new commits.

The scheduler checks a burst checkout on restart only for a confirmed start with no saved result. A failed check adds `burst_checkout` with value `unpublished` to the interrupted completion. An already saved response is preserved. The hosted worktrees step exercises CLI checks and runs `tests/burst_recovery.py` against SQLite and a loopback hub. The fixture uses repository names and managed metadata in place of remote URLs, bot-specific Git credentials or network fetches. A clean local mirror cannot demonstrate live upstream availability.

For a normal fixture turn, seed the managed Git repository with `worktree sync`. The assignment must identify a guest with `burst_guest` or a `burst_preparation` ticket and explicitly name its `fixture_repository`. The attempt must name that same repository in `burst_repository`. An ordinary alias cannot synchronize it while assigned to a guest. The heartbeat advertises the ticket for a clean, published, idle checkout with a valid configuration. Aliases sharing the checkout wait for the current holder to settle.

Before start, a missing or mismatched checkout yields an interrupted completion with `burst_checkout` set to `mismatch`. The runner checks again after acknowledging start. It launches the fixed fake CLI in the managed base and closes its process before settlement. Only a completed, clean turn with a current matching assignment can advance the local mirror. Interrupted and failed turns receive a read-only check. Unpublished changes remain in place and produce an interrupted completion with `unpublished`. The eight-turn hub scenario covers a committed update, a dirty draft, a local-only commit, assignment and manifest mismatches and a change during acknowledgement. Its launch counter is explicitly ignored in Git. Task lanes and memory-pass runs cannot borrow the main guest checkout. No live redaction service, credential resolution or network push is exercised.

The optimized macOS check at job `161739014588` exposed an unexpected dirty checkout after the first provider committed. In the passing rerun at job `161741649302`, the isolated `/usr/bin/python3` probe showed that a relative `HOME=.` created `Library/Caches/com.apple.python` in an otherwise empty directory. With `-B` the same imports created no files. The burst test provider now disables bytecode writes and supplies the same stripped Git environment as the runner. Publication still requires a clean tree. The check prints only fixed diagnostic labels and Boolean observations.
