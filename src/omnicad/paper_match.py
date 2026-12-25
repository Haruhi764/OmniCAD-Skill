"""Capacity-aware matching of duplicate paper records under a point tolerance."""
from collections import Counter, defaultdict, deque
from itertools import product
from math import floor, hypot, isfinite


_NEIGHBORS = tuple(product((-1, 0, 1), repeat=2))


def _candidates(targets, tolerance):
    # An orientation reversal can swap ends (or the two internal controls).
    # Use the least crowded such neighborhood for a fan or a closed curve.
    def cells(item):
        kind, points = item
        for i, (x, y) in enumerate(points):
            x, y = x/tolerance, y/tolerance
            if not isfinite(x) or not isfinite(y):
                raise ValueError("Coordinates exceed the comparison grid")
            yield kind, len(points) == 4 and i in (1, 2), floor(x), floor(y)

    bins = defaultdict(list)
    for j, item in enumerate(targets):
        for key in set(cells(item)):
            bins[key].append(j)

    def candidates(item):
        best = None
        for kind, role, x, y in cells(item):
            nearby = [bins.get((kind, role, x+u, y+v), ()) for u, v in _NEIGHBORS]
            count = sum(map(len, nearby))
            if count == 0:
                return
            if best is None or count < best:
                best, chosen = count, nearby
            if best <= 4:
                break
        visited = set()
        points = item[1]
        for group in chosen:
            for j in group:
                if j in visited:
                    continue
                visited.add(j)
                other = targets[j][1]
                if len(other) != len(points):
                    continue
                best_edge = None
                for aligned in ((other, other[::-1]) if len(points) > 1 else (other,)):
                    shift = 0.
                    for (x, y), (u, v) in zip(points, aligned):
                        shift = max(shift, hypot(x-u, y-v))
                        if shift > tolerance:
                            break
                    else:
                        edge = shift, j, aligned
                        if best_edge is None or edge < best_edge:
                            best_edge = edge
                if best_edge is not None:
                    yield best_edge

    return candidates


def pair_records(left, right, tolerance):
    """Return one entry per source and the extra targets, both in input order."""
    if left == right:
        return [(0., points) for _, points in left], []
    demand, capacity = Counter(left), Counter(right)
    if demand == capacity:
        return [(0., points) for _, points in left], []
    targets = list(capacity)
    candidates = _candidates(targets, tolerance)
    # Sparse sheets usually have a distinct nearest target for each source.
    # In that case every source with a neighbor is matched, already maximal.
    if len(demand) == len(left) and len(capacity) == len(right):
        occupied = bytearray(len(right))
        unique = []
        for item in left:
            edge = min(candidates(item), default=None)
            if edge is None:
                unique.append(None)
            elif occupied[edge[1]]:
                break
            else:
                occupied[edge[1]] = 1
                unique.append((edge[0], edge[2]))
        else:
            return unique, [item for j, item in enumerate(right) if not occupied[j]]

    free = list(capacity.values())
    owners = [dict() for _ in targets]

    def give(item, edge, count):
        shift, j, aligned = edge
        owners[j][item] = (owners[j].get(item, (0,))[0] + count, shift, aligned)
        free[j] -= count
        demand[item] -= count

    # Seed exact matches. Every assignment, including these, can be rerouted.
    for j, item in enumerate(targets):
        if demand[item]:
            give(item, (0., j, item[1]), min(free[j], demand[item]))
    if any(demand.values()):
        for item, count in demand.items():
            if count:
                for edge in sorted(candidates(item)):
                    if free[edge[1]]:
                        give(item, edge, min(free[edge[1]], demand[item]))
                    if not demand[item]:
                        break

    def augment(root):
        # A backward edge has the capacity already owned by that source.
        queue = deque([root])
        previous, parents = {root: None}, {}
        while queue:
            current = queue.popleft()
            for edge in candidates(current):
                j = edge[1]
                if j in parents:
                    continue
                parents[j] = current, edge
                if not free[j]:
                    for owner in owners[j]:
                        if owner not in previous:
                            previous[owner] = j
                            queue.append(owner)
                    continue
                amount = min(demand[root], free[j])
                steps = []
                while j is not None:
                    item, edge = parents[j]
                    j = previous[item]
                    steps.append((item, edge, j))
                    if j is not None:
                        amount = min(amount, owners[j][item][0])
                for item, edge, old in steps:
                    if old is not None:
                        count, shift, aligned = owners[old][item]
                        if count == amount:
                            del owners[old][item]
                        else:
                            owners[old][item] = count-amount, shift, aligned
                        free[old] += amount
                        demand[item] += amount
                    give(item, edge, amount)
                return True
        return False

    for root in demand:
        while demand[root] and augment(root):
            pass

    duplicates = len(demand) != len(left)
    pairs = defaultdict(list) if duplicates else {}
    for j, allocated in enumerate(owners):
        capacity[targets[j]] = free[j]
        for item, (count, shift, aligned) in allocated.items():
            if duplicates:
                pairs[item].extend([(shift, aligned)] * count)
            else:
                pairs[item] = shift, aligned
    extra = []
    if any(free):
        for item in reversed(right):
            if capacity[item]:
                extra.append(item)
                capacity[item] -= 1
    if not duplicates:
        return [pairs.get(item) for item in left], extra[::-1]
    return [pairs[item].pop() if pairs[item] else None for item in left], extra[::-1]
