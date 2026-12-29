# Development isolation

The `isolation` command accepts one JSON object per line inside an exclusively locked synthetic workspace. The stdin stream represents one supervisor lifetime. A second process can recover the fixed scratch slots after the first exits. No command takes OS account names or signals a supplied PID. The `launch`, `sweep_turn` and `adopt` operations act on real processes and files, see [real hosts](real-host.md). The rest of this page covers the simulated operations.

| Operation | Behavior | Hosted scenario in tests/isolation.py |
| --- | --- | --- |
| identity | Decide whether logical isolation is active for a supplied UID, GID and supervisor | ownership |
| pool, take, release | Reserve IDs 10100 through 10163 on simulated Linux. Refuse supervisor overlap, stale release or a still-busy slot. Clean scratch on release and boot | ownership |
| pool | Check private directory modes and current ownership by descriptor. Quarantine aliases, special files, extra entries and nonprivate directories | hostile_fixtures |
| limits | Compute memory and CPU budgets and bounded scope names. Evaluate synthetic cgroup v2 membership, parent limits and OOM counters. Code 125 represents a required job scope that failed admission | limits |
| sandbox | Apply idle timing, clean exit and supervisor restart rules. Inspect a local systemd directory fixture and produce a simulated browser flag string | sandbox |
| sweep | Select eligible leftovers using synthetic parent, process group, session, cgroup, turn mark, PID birth time and protected tree data | sweep |
| probe | Use real POSIX child processes to check OS limits and process group termination | sweep |

The C probe operates only inside the private temporary workspace and on children it creates. The Linux child sets no-new-privileges, CPU time and address-space limits, verifies its umask on a private test file and observes an actual file-size limit failure. A separate pair of children checks that terminating and waiting for one process group leaves its sibling alive. Both children are reaped. The job executor independently enforces its own address-space limit in a fixed workload child.

## Boundaries

The `cloud` fixture validates the synthetic marker in `base/cloud-machine.json`. It checks the parent and file permissions, links, structure and logical user. Foreign ownership is simulated. The `searches` operation classifies broad synthetic search argument lists and selects tracked processes only after two consecutive busy observations. A changed process start time clears eligibility. The cloud and searches scenarios in `tests/isolation.py` exercise these policies.

Slots are directories owned by the test process. Logical IDs never become host identities. Startup recovery is confined to a single known filename in each private slot. Unexpected entries prevent reuse. Apart from `launch` and `adopt`, the supervisor does not change users or groups, adopt arbitrary directory trees, alter a shared checkout, or manage real user sessions. The selection algorithm uses snapshots and defers ambiguous process ancestry. No global process table, environment, command line or live cgroup data is read. No systemd service, privileged helper, real browser, container, cgroup controller or host restart is exercised. The policy results do not confer execution privileges or change a running provider's limits. Other operating systems are represented by fixture fields only.

Run `python3 tests/isolation.py <binary>` on the hosted worker. Hosted run records track results separately.
