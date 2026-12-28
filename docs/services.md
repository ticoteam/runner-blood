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
