#!/usr/bin/python3 -B
"""Say whether what a program holds grows, or only what its allocator keeps: report.py HEAP_LOG PROGRAM"""
from collections import Counter, defaultdict
import re
import statistics
import subprocess
import sys

EVERY = 16
looks, sizes, held, bases = [], defaultdict(dict), [], []
for line in open(sys.argv[1]):
    word = line.split()
    if word[0] in ("look", "idle", "trimmed"):
        looks.append((word[0], int(word[1]), dict(zip(word[2::2], map(int, word[3::2])))))
    elif word[0] == "size":
        sizes[int(word[1])][int(word[2])] = int(word[3])
    elif word[0] == "held":
        held.append((int(word[1]), int(word[2]), tuple(int(part, 16) for part in word[3:])))
    elif len(word) >= 6 and word[5] == sys.argv[2]:
        begin, end = (int(part, 16) for part in word[0].split("-"))
        bases.append((begin, end, int(word[2], 16)))
rows = [row for what, _, row in looks if what == "look"][3:]
rows = rows[len(rows) // 5:]
third = len(rows) // 3
print("measure: median of each third after warm-up")
for name in rows[0]:
    print(f"  {name:10}", *(f"{statistics.median(row[name] for row in rows[at * third:(at + 1) * third]):10.0f}" for at in range(3)))
print("every ten minutes: seconds, live_kb, blocks, heaps_kb, free_kb, anon_kb")
steady = [(at, row) for what, at, row in looks if what == "look"]
for start in range(0, steady[-1][0] + 1, 600):
    part = [row for at, row in steady if start <= at < start + 600]
    if part:
        print("  ", start, *(round(statistics.median(row[name] for row in part)) for name in ("live_kb", "blocks", "heaps_kb", "free_kb", "anon_kb")))
for what, at, row in looks:
    if what != "look":
        print(what, at, row)
last = looks[-1][1]
times = sorted(sizes)
if len(times) > 2:
    print("block sizes that rose most between", times[1], "and", times[-2], "seconds: size, blocks then, blocks later")
    rose = sorted(((sizes[times[-2]].get(size, 0) - sizes[times[1]].get(size, 0)) * size, size) for size in sizes[times[-2]] | sizes[times[1]])
    for more, size in rose[::-1][:15]:
        print("  ", size, sizes[times[1]].get(size, 0), sizes[times[-2]].get(size, 0), f"{more // 1024} kB")
OWN = re.compile(r"<*&?(mut )?(__rust|__rdl|alloc|core|std|hashbrown|malloc|calloc|realloc|born)\b")
names = {}
wanted = sorted({at for _, _, stack in held for at in stack if any(low <= at < high for low, high, _ in bases)})
if wanted:
    origin = min(low for low, _, offset in bases if offset == 0)
    asked = "\n".join(hex(at - origin - 1) for at in wanted)
    said = subprocess.run(["addr2line", "-afiCe", sys.argv[2]], input=asked, capture_output=True, text=True, check=True).stdout
    # One block of lines for each address: itself, then a name and a place for every call the compiler put in line.
    for at, block in zip(wanted, re.split(r"^0x[0-9a-f]+\n", said, flags=re.M)[1:], strict=True):
        lines = block.splitlines()
        names[at] = [f"{re.sub(r'::h[0-9a-f]{16}$', '', name)} {'/'.join(where.split('/')[-2:])}"
                     for name, where in zip(lines[::2], lines[1::2]) if not OWN.match(name)]
groups, ages = Counter(), defaultdict(list)
for born, size, stack in held:
    if born < last * .1:
        continue  # Made while it warmed up.
    key = tuple(name for at in stack for name in names.get(at, ()))[:9]
    groups[key] += size * EVERY
    ages[key].append(born)
print("still held at rest, made after the first tenth, estimated from one block in", EVERY)
for key, total in groups.most_common(25):
    born = sorted(ages[key])
    print(f"  {total / 1024:.0f} kB, {len(born)} sampled, made at {born[0]}..{born[len(born) // 2]}..{born[-1]} s")
    for name in key:
        print("      ", name[:200])
