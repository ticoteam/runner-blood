# Displays, browser exits and certificate selection

These notes compare the real registration path with the Rust runner in Tico v0.6.618. The original fixture could simulate many of these operations. Its success said little about whether a provider could open a display or use a proxy on a registered computer.

## Virtual displays

On Linux, `screen status` checks the local setting, Xvfb, x11vnc and either matchbox or openbox. A nonblank `TICO_SCREEN` takes precedence over the saved setting. Cloud machines default to on when the setting is absent. The runner advertises `screen_v1` only after its own X server and the sockets for both view and control are ready and the hub has offered support.

The main 1440×900 display uses the first free number from 99 through 120, or the exact number in `TICO_SCREEN_DISPLAY` such as `:101`. A turn normally has its own display from 121 through 199. If that fails, the runner falls back to the main screen. `TICO_TURN_DISPLAYS=off` selects that screen for every turn. A turn on a single-user computer can get a temporary browser profile. A named browser exit takes priority over that profile.

The runner checks the X lock and the VNC peer process. Both VNC servers listen on private Unix sockets with TCP disabled. The runner attaches a hub offer to the turn that owned a display when it asked for the offer. A display number alone cannot identify a turn, because another turn can reuse it.

## Browser exits

When the hub assigns a bot a browser exit, the provider receives a loopback proxy and Chromium flags. An explicit null withdraws the route. A watcher that omits the field leaves a previous binding alone. Each browser connection needs its own ticket from the hub. A failed grant returns a proxy error. A failed listener prevents launch. The runner never substitutes a direct connection for a refused ticket.

The sharing computer opens its outgoing relay link only when the hub's heartbeat says the owner has enabled sharing. It restricts destinations to ports 80 and 443 and checks the actual socket address before connecting. It excludes private and local addresses, gateways, and the public addresses the relay reports for this computer. A missing public IPv4 observation disables IPv4 destinations, including IPv4 carried in translation addresses. WebSocket handshakes and address observations use direct connections. Normal hub HTTPS requests retain the operator's proxy settings.

## Certificate selection

The HTTPS client requires peer and hostname validation for the destination and, when used, the TLS proxy. An explicit `TICO_CA_BUNDLE` must be readable and contain a complete PEM certificate block. libcurl performs certificate validation. A failed validation never triggers a retry against different roots. A tool running inside a turn may use `SSL_CERT_FILE` when no Tico bundle was configured.

Without an override the runner leaves native trust selection to a macOS libcurl reporting SecureTransport or SecTrust. Other builds use libcurl's configured CA file when available, then the distribution's standard files. The final fallback is an existing `tico-ca-bundle.pem` beside the executable. The Blood project has no pinned public CA bundle to ship, so a minimal image without system roots still needs a provisioned file. Rust ships an embedded fallback.

## Checks and limits

Run these checks on a disposable Linux Tico Cloud machine with Xvfb, x11vnc and openbox installed.

| Command | What it exercises |
| --- | --- |
| `python3 tests/real_screen.py "$RUNNER"` | Local settings, environment precedence and missing tools |
| `python3 tests/real_screen_host.py "$RUNNER"` | Real Xvfb and RFB handshakes over WebSockets, a stand-in Pi turn and cleanup |
| `python3 tests/real_browser_exit.py "$RUNNER"` | Loopback proxy, CONNECT and HTTP, denied routes, sharing refusal and withdrawal |
| `python3 tests/full_transport_auth.py "$RUNNER"` | Private TLS enrollment, rejected roots and a local TLS proxy that stops at CONNECT |

These checks use synthetic registrations, keys and accounts. They do not establish successful public internet forwarding, a production corporate proxy chain, a keychain-only enterprise CA, or native routing-table behavior on macOS. The absence of an embedded fallback is an outstanding parity gap. The checks make no speed comparison.
