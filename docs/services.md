# Optional integrations in memory

`services` accepts JSON lines and returns a result per operation. Its Blood API has no environment, filesystem, network or process capabilities. Only the test driver launches the binary. No real browser, proxy, DNS query, model transport, credential or account participates. These fixtures do not advertise production readiness.

| Operation | Observable behavior | Hosted test in tests/services.py |
| --- | --- | --- |
| mcp | Deduplicate declarations before grants by URL and variable. Reserve the tico name and suffix collisions. Validate headers, missing grants, transport and fixture URLs. Produce provider-specific configuration | mcp |
| browser | Open up to eight profile sessions, expire at 15 minutes, handle form navigation, reject stale element IDs, mask synthetic fills and track clipboard occupancy | browser |
| relay | Restrict gateway and tool routes, model separation, grant lifecycle, pause and resume, bounded replies, rate limit reset, redirects and truncated responses | relay |
| exit | Consume one ticket per request, enforce simulated sharing and availability, browser port and public-address policy, model route and method checks | exits |
| tunnel | Validate synthetic browser or model opens and consume each fixture ticket once | tunnels |
| proxy | Track bot-specific proxy identities, overlapping user grants, shared access, watcher and claim behavior, and heartbeat expiry | proxy_leases |
| model | Check request metadata, model upload budgets, provider header selection and transport results across retries | model_requests, model_transport |

## Boundaries

The MCP fixture accepts symbolic variable names in `variables` and placeholder text in a tool's `mcp.headers`. It never accepts variable values. Supported endpoints are paths below `https://fixture.invalid/` and `http://127.0.0.1/`, parsed as strings only. Antigravity gets a fixed synthetic value, Codex uses environment references and Claude and Pi retain placeholders. Pi uses deferred exposure. Generic remote addresses, reachability polling, full secret-shape scanning and live tool discovery remain unverified.

Browser profiles use two in-memory pages, `fixture://form` and `fixture://result`. Read returns ephemeral IDs used by fill, type and click. The `secret` field is a boolean stand-in. Copy and fill store no supplied text. The driver supports back, key input, scrolling and close. Browser launch, real DOM isolation, CDP, graphics, clipboard integration, browser queues, screenshots, downloads and uploads remain unverified.

Relay calls consume chunk lengths and a synthetic status. They cannot receive or forward body bytes, headers or keys. Exit decisions use an injected address class. The service driver models proxy and tunnel decisions in memory. Real peer identity, IP classification, DNS, address pinning, TLS, raw HTTP parsing, byte streaming, account policy, credential exchange and live network backpressure are unproved.

## Exit decisions

The service driver exposes `tunnel`, `proxy` and `model`. Managed turns
also share their grant checks and model body reservations. The driver operations
consume synthetic metadata in `meta`. They have no transport or credential
store. URL strings in the result describe the selected route.

* `tunnels` checks an open envelope, a bounded tunnel identifier, a 64-digit
  hexadecimal placeholder and the default browser kind. The only accepted
  nonempty destination is `fixture.invalid`. No ticket appears in the response.
* `proxy_leases` checks overlapping temporary grants, persistent shared access,
  denial for unrecognized peers under isolation, and the distinction between
  a missing browser exit and an explicit null. A stale removal cannot stop a
  replacement. A heartbeat leaves recently used proxies and named bots alone.
  This does not demonstrate listener shutdown or operating system UID discovery.
* `model_requests` supplies a fixed loopback authority, header names and
  lengths. It checks both Claude message paths, the exact beta query, Codex
  inference and compaction, and rejection of incompatible methods, duplicate
  names, ambiguous framing, oversized requests and content encodings. Only
  protocol names selected for the provider appear in the result.
* `model_transport` exercises a 32 MiB per-request limit and an aggregate
  256 MiB local upload budget rounded up to KiB. A simulated upload frees its
  reservation before the reply. The fixture also caps pending requests at 64
  per attempt and retains at most 256 attempts per driver process. A full
  budget returns busy immediately. Waiting for a permit and the separate
  remote budget remain unmeasured.
* A complete provider response, including a 401, settles the attempt's
  transport successfully. A truncated response or an offline refusal records
  a failure. A token count cannot change an inference result. The most recent
  settled inference or compaction wins over a late earlier result. Response
  headers use short symbolic sample values. The 429 case checks the complete
  set of permitted sample headers and four omitted names.

Run `python3 tests/services.py <binary>` on the hosted worker. See the centralized run records for actual outcomes and failures.

## Per-bot MCP selection

The `perbot` operation combines declared MCP tools with the run's grants. `held` contains symbolic variable names available for this run. The resolver checks authorization and transport support before deduplicating URL and variable pairs. If another declaration passes for the same pair, it suppresses the duplicate omission. The per-bot service test covers missing grants, unsupported transports and grants absent from the original declaration. The same grants yield an additional SSE connection for Claude and an explicit transport omission for Codex. This models selection only. No credentials are resolved and no MCP request is sent.

## CDP framing and synthetic screen sessions

The `cdp` operation has in-memory `call`, `bytes` and `close` verbs. Each call retains its wire ID for up to 120 seconds. The parser accepts NUL-separated fragments, delivers a known reply only once, skips events and unknown IDs, and drops a waiter on simulated send failure. At most 64 calls and one MiB of incomplete frame data are held. Methods are limited to two read requests and navigation to the two fixture pages. This is a bounded framing test without a browser transport.

`screen` takes `lock`, `configure`, `reserve`, `release`, `report` and `session` operations. It uses synthetic holder records, a shared display from 99 through 120 or a checked override, and distinct per-turn displays from 121 through 199. Only a boolean true control field chooses the simulated control endpoint. Other values select view. The scheduler accepts a screen configuration in `fixture_screen` on a heartbeat, reserves a display for a `fixture_turn_display` attempt, reports active displays when supported, and removes the reservation on settlement. The bridge test checks a reservation through a live synthetic turn and its release during a drain. No real display, window manager, input device, VNC client, WebSocket, desktop image or host process participates.

### Managed listing

The heartbeat publishes `readiness.screen` while configured. Available screens also offer `screen_v1`. A hub can decline that capability by index and still receive readiness. Enable `synthetic.screen_sessions` locally to poll the loopback `runners/me/screen/sessions` route when the fixture screen is available. The scheduler polls on availability, ready, reset, a live stream dropping, or `screen_open`. A quiet or disconnected stream uses a ten-second interval. A recently active stream uses twenty seconds. An open hint wakes only the screen poller.

Each listing has a three-second deadline, a 64 KiB decoding limit and at most 64 session rows. One request runs at a time. Additional hints coalesce, with at least 100 ms between starts. Up to 16 unique synthetic views can remain open. An absent display selects the synthetic main screen. A specific target must match an advertised reservation with one running fake provider for that bot. The same attempt must still own it when the response arrives. A requested control session is refused by this managed path. View records contain identifiers and a deadline only. The optional synthetic `expires_in` counts seconds from request start and can shorten the 61-minute limit. Losing the lease, closing the display or retiring its provider invalidates the view. With `synthetic.observe_bridge`, the private `screen.json` diagnostic contains the current records and counters.

[screen_poll.py](../tests/screen_poll.py) holds a real fake-provider subprocess at a marker, drives the loopback listing from the event stream and verifies the provider can still send a delta during a delayed response. It checks invalid identifiers, wrong displays and bots, control refusal, expiry, duplicate suppression, overflow, coalescing and a stale listing that arrives after release. No display connection, screen capture, control or external transport is attempted.

`screen_policy` checks environment precedence, explicit settings and cloud
defaults. Unsupported hubs and disabled screens omit readiness. An enabled
screen reports platform, missing tools, startup failure or a missing view
or control endpoint in that order. A busy display identifies the holder only
when the fixture supplies a live PID. `screen_sessions` exercises capacity,
hub compatibility, main display fallback and URL construction for the two
fixture origins. A live push changes polling from 10 to 20 seconds. Silence
for 55 seconds or a stream drop restores the shorter interval.

## Burst recovery with the local Git fixture

The separate worktree CLI provides `burst-ready` and `burst-publish` for a managed synthetic repository. Both check the fixture marker, tracked fixture file, clean status, main branch and matching bare mirror. Readiness requires the commit to be reachable in the mirror itself. An explicit publication may fast-forward that mirror. Recovery only reads the checkout and never publishes new commits.

The scheduler checks a burst checkout on restart only for a confirmed start with no saved result. A failed check adds `burst_checkout` with value `unpublished` to the interrupted completion. An already saved response is preserved. The hosted worktrees step exercises CLI checks and runs `tests/burst_recovery.py` against SQLite and a loopback hub. The fixture uses repository names and managed metadata in place of remote URLs, bot-specific Git credentials or network fetches. A clean local mirror cannot demonstrate live upstream availability.

For a normal fixture turn, seed the managed Git repository with `worktree sync`. The assignment must identify a guest with `burst_guest` or a `burst_preparation` ticket and explicitly name its `fixture_repository`. The attempt must name that same repository in `burst_repository`. An ordinary alias cannot synchronize it while assigned to a guest. The heartbeat advertises the ticket for a clean, published, idle checkout with a valid configuration. Aliases sharing the checkout wait for the current holder to settle.

Before start, a missing or mismatched checkout yields an interrupted completion with `burst_checkout` set to `mismatch`. The runner checks again after acknowledging start. It launches the fixed fake CLI in the managed base and closes its process before settlement. Only a completed, clean turn with a current matching assignment can advance the local mirror. Interrupted and failed turns receive a read-only check. Unpublished changes remain in place and produce an interrupted completion with `unpublished`. The eight-turn hub scenario covers a committed update, a dirty draft, a local-only commit, assignment and manifest mismatches and a change during acknowledgement. Its launch counter is explicitly ignored in Git. Task lanes and memory-pass runs cannot borrow the main guest checkout. No live redaction service, credential resolution or network push is exercised.

The optimized macOS check at job `161739014588` exposed an unexpected dirty checkout after the first provider committed. In the passing rerun at job `161741649302`, the isolated `/usr/bin/python3` probe showed that a relative `HOME=.` created `Library/Caches/com.apple.python` in an otherwise empty directory. With `-B` the same imports created no files. The burst test provider now disables bytecode writes and supplies the same stripped Git environment as the runner. Publication still requires a clean tree. The check prints only fixed diagnostic labels and Boolean observations.

## Managed browser grant transport

[Eight managed exchanges](../tests/channel.py) passed on [Ubuntu x64](https://github.com/ticoteam/runner-blood/actions/runs/52320638128).
An explicit fixture request for an exchange uses a nonblocking connection
to the numeric loopback hub. Blood checks the WebSocket upgrade and frames.
The peer decodes the masked binary request and replies with fixed fixture
bytes. Tests check wrong payload, wrong accept value, refused upgrade,
unexpected binary first frame, masked server frame, EOF and timeout.
Another turn completes while the exchange waits. There is no arbitrary
destination, browser connection or forwarding. The managed runner still
withholds the browser exit offer. The same run passed the synthetic screen
polling and stale ownership checks above.

## Managed synthetic model traffic

With `synthetic.model_channel` enabled, one named synthetic Claude or Codex plan can use an inherited socket. The child sends one POST at a time to a literal test authority. With `Connection: keep-alive` it can start a new request after each reply, using a fresh grant and WebSocket. The runner enforces the exact path, method, placeholder authorization, header and body limits, rebuilds the provider header allowlist and asks the same numeric loopback hub for a grant. Provider host names are labels inside the wire bytes. The transport never resolves them. A private WebSocket carries masked binary frames of at most 65,536 bytes and an empty final frame. A 204 response or a separate zero chunk ends a reply. A broken inference response can yield an unsuccessful turn. Counting tokens does not decide that outcome.

[The hosted check at 12ef5b7](https://github.com/ticoteam/runner-blood/actions/runs/52350670152/job/161917210407) passed all 18 [model cases](../tests/model_endpoint.py). The job failed a separate Claude timing assertion. [1ffe684](https://github.com/ticoteam/runner-blood/actions/runs/52351465286) passed the focused job including those cases. The largest integration body was 131,328 bytes. The 32 MiB request and 256 MiB aggregate limits are tested separately with synthetic sizes. [c50fde3](https://github.com/ticoteam/runner-blood/actions/runs/52355110404/job/161932431022) added 16 sequential scenarios including a pause of 11 seconds, token counting after a cut reply, compaction, a spent ticket, cancellation and recovery. A cut response on the retained fixture socket ends with the test-only line `truncated`. A real HTTP connection would close instead. One connection still carries one request at a time. With `synthetic.model_lanes` a turn gets up to that many connections, each with its own grant, and the `overlap` case of the same driver answers three at once. That case has not run yet. Retries by real tools, account sharing, a downstream provider and a network listener are not covered. All three model exit capability offers stay withheld.

### Model request selection

[9521aa0](https://github.com/ticoteam/runner-blood/actions/runs/52360257171/job/161950098711) passed the managed exchanges on Ubuntu x64, including the request tables at lines 310 and 612 of the pinned model exit tests. The fake child checks the complete 400 reply. The hub checks that refusals request no grant and send no bytes to the synthetic relay. Empty inference and compaction requests use the canonical route and yield when the relay is offline. The full model driver took 43.87 s and 2.87 CPU seconds. The largest process used 24,772 KiB. Header tabs are rejected more strictly here. The tests leave real credential substitution, account headers and relay nonce behavior unverified.

## Read-only hub tools on a managed Antigravity turn

The development option `synthetic.team_tool` permits a stdio child for Antigravity in a root fixture workspace. A Boolean `hub_mcp: false` on the attempt disables the built-in server and sets `HUB_MCP=off`. Omission, null and true leave the option enabled. The provider's environment and server selection are part of the process reuse decision. Changing the switch requires a new process with the saved conversation. The synthetic fixture does not accept a host address, executable or file from a tool argument.

The [dispatcher](../src/services/team_routes.blood) exposes `tico_team_show`, `tico_mention_search` and a restricted `tico_call` using a tool name or GET on `org` or `mentions`. Both forms share the same query validation, escaping and size limit. An array response stays an array in text and gets a `result` wrapper in structured content. Invalid tool arguments produce a tool error. Invalid JSON-RPC parameters have a protocol error. The [stdio process](../src/services/team_tool.blood) checks its anonymous turn marker again after each hub request. It caches successful identity discovery for that server and retries failures. Tool packs affect the listing. A generic call needs a known caller and the rules owner gets neither read.

The [managed tests](../tests/agy_tools.py) use only synthetic loopback data. They exercise a parked call, marker rotation, a failed identity read, a hidden core pack and seven consecutive claims on one conversation. Wider route discovery, writes, delegated calls, full per-tool schemas and error details, and built-in server launches on Claude and Codex remain incomplete. The [public protocol](https://github.com/ticoteam/tico/blob/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/clients/commands/_mcp.py) supports more tools and route forms.

### Deferred Pi tools

The [managed Pi path](../src/services/pi_tools.blood) includes the server list in the agent directory identity. Every new settings directory gets an `mcp.json`, even when the list is empty. A disabled wake cannot read the preceding chat's configuration through its assigned directory. Returning to the same settings reuses the files. This adds configuration work on first use compared with the measured revision.

In a root synthetic workspace the same development switch enables the built-in `tico` tool. Its configuration stores symbolic variable names. The [fake Pi process](../tests/pi_tools.py) expands the marker reference and starts the actual stdio child. The runner accepts only an inherited anonymous fixture descriptor. Two prompts must share both processes while their hub reads carry different attempt markers. The disabled third prompt gets a new Pi process without this server. The fourth prompt returns to the first settings directory.

A fixture project can declare inert HTTP entries or the single fixed fake stdio command in a small `.mcp.json`. The runner reserves the built-in name, gives approved declarations precedence and drops project environment values. The project child sees empty model keys and an empty hub marker. This exercises configuration and process behavior without external server discovery. Nested task checkouts and pages do not get this root integration. Arbitrary commands, project-specific variable exceptions, vendor expansion semantics and real network transports remain outside the fixture.
