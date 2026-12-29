"""How two builds are compared, for both tables of the benchmark."""
from statistics import median


def number(value, digits, sign=False):
    return f"{value:{'+' if sign else ''}.{digits}f}"


def spread(values, digits, sign=False):
    if not values:
        return "no result"
    shown = [number(value, digits, sign) for value in (median(values), min(values), max(values))]
    return shown[0] if shown[1] == shown[2] else f"{shown[0]} ({shown[1]} to {shown[2]})"


def compared(left, right, digits):
    """Differences left minus right, worker by worker."""
    if not left or not right:
        return "no result"
    base = median(right.values())
    share = f" {100 * (median(left.values()) / base - 1):+.0f}%" if base else ""
    gaps = [left[worker] - right[worker] for worker in sorted(left.keys() & right.keys())]
    if not gaps:
        return "no result"
    same = max(sum(gap > 0 for gap in gaps), sum(gap < 0 for gap in gaps))
    return f"{spread(gaps, digits, True)}{share}, {same}/{len(gaps)}{' =' if same == len(gaps) else ''}"


def worse(build, old, again, digits, sign):
    """Whether a build is worse than the old runner beyond the noise, by how much, and the noise.

    `old` and `again` are the same program, so their differences are noise. The
    build is compared with the mean of the two, worker by worker. It is worse if
      1. it is worse in every worker, or in all but one when there are six or more,
      2. its median difference is larger than the noise: the largest difference
         between the two copies in any worker, the one worst worker left out
         when there are six or more, and
      3. the difference shows in the digits of the table.
    One worker is left out because a hosted machine can stall for a moment, and
    such a stall must neither hide a slow row nor make one."""
    workers = sorted(build.keys() & old.keys() & again.keys())
    if len(workers) < 2:
        return None
    spare = 1 if len(workers) >= 6 else 0
    gaps = [sign * (build[worker] - (old[worker] + again[worker]) / 2) for worker in workers]
    noise = sorted(abs(again[worker] - old[worker]) for worker in workers)[-1 - spare]
    agree = sum(gap > 0 for gap in gaps) >= len(gaps) - spare
    return agree and median(gaps) > noise and median(gaps) >= 10 ** -digits / 2, sign * median(gaps), noise, agree
