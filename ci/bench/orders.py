"""Which build runs when, for both halves of the benchmark."""
import itertools


def orders(count):
    """Sequences in which every build takes every place equally often and follows every other equally often."""
    if count <= 3:
        return list(itertools.permutations(range(count)))
    first = [0]
    for step in range(1, count):
        first.append((first[-1] + (step if step % 2 else -step)) % count)
    rows = [[(place + shift) % count for place in first] for shift in range(count)]
    return rows + [row[::-1] for row in rows] if count % 2 else rows
