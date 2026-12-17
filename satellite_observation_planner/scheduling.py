"""Fixed-interval scheduling. No UI, network, or orbital calculations here."""

from bisect import bisect_right
from itertools import combinations

from models import ObservationInterval, ObservationSchedule


def _prepare(intervals) -> list[ObservationInterval]:
    items = list(intervals)
    if any(not isinstance(i, ObservationInterval) for i in items):
        raise ValueError("Expected ObservationInterval objects.")
    if len({i.interval_id for i in items}) != len(items):
        raise ValueError("Duplicate interval IDs.")
    return sorted(items, key=lambda i: (i.end, i.start, i.interval_id))


def weighted_interval_schedule(intervals) -> ObservationSchedule:
    """Maximize total priority in O(n log n) time and O(n) space.

    A tie skips the current interval. Only earlier indices participate in the
    predecessor search; adjacency (end == next.start) is compatible.
    """
    items = _prepare(intervals)
    ends = [i.end for i in items]
    previous = [bisect_right(ends, i.start, hi=index) - 1 for index, i in enumerate(items)]
    optimum = [0] * (len(items) + 1)
    take = [False] * len(items)
    for index, item in enumerate(items):
        included = item.priority + optimum[previous[index] + 1]
        take[index] = included > optimum[index]
        optimum[index + 1] = included if take[index] else optimum[index]
    chosen = []
    index = len(items) - 1
    while index >= 0:
        if take[index]:
            chosen.append(items[index])
            index = previous[index]
        else:
            index -= 1
    return ObservationSchedule(tuple(reversed(chosen)), "dp")


def earliest_finish_schedule(intervals) -> ObservationSchedule:
    """Maximize count (not priority), O(n log n) including sorting."""
    chosen = []
    for item in _prepare(intervals):
        if not chosen or chosen[-1].end <= item.start:
            chosen.append(item)
    return ObservationSchedule(tuple(chosen), "greedy")


def exhaustive_schedule(intervals, objective: str = "priority") -> ObservationSchedule:
    """Independent O(n*2**n) oracle; at most 18 intervals, never used by normal UI.

    Sort subsets by start and compare every adjacent pair, independently of
    the DP predecessor code. ``count`` verifies the greedy cardinality claim.
    """
    items = list(intervals)
    if len(items) > 18:
        raise ValueError("Exhaustive search is limited to 18 intervals.")
    if objective not in ("priority", "count"):
        raise ValueError("Unknown objective.")
    _prepare(items)  # shared input validation only
    best, best_score = (), 0
    chronological = sorted(items, key=lambda i: (i.start, i.end, i.interval_id))
    for size in range(1, len(items) + 1):
        for subset in combinations(chronological, size):
            if any(a.end > b.start for a, b in zip(subset, subset[1:])):
                continue
            score = sum(i.priority for i in subset) if objective == "priority" else len(subset)
            if score > best_score:
                best, best_score = subset, score
    return ObservationSchedule(best, f"exhaustive_{objective}")


def benchmark(repeats=7):
    """Print reproducible scheduling evidence; create no report files.

    Synthetic intervals are explicitly separated from the real replay.
    Each solver is warmed once, timed with perf_counter_ns, and summarized
    by its median. Candidate generation and network are outside these times.
    """
    import platform
    import random
    import statistics
    from datetime import datetime, timedelta
    from time import perf_counter_ns

    from models import UTC
    from prediction import replay_plan

    if repeats < 1:
        raise ValueError("repeats must be positive")
    _, snapshot, real = replay_plan()
    datasets = [("real", real.prediction.intervals)]
    for size in (10, 100, 1000, 10000):
        rng = random.Random(507 + size)
        base = datetime(2026, 1, 1, tzinfo=UTC)
        items = []
        for index in range(size):
            start = base + timedelta(seconds=rng.randrange(86400))
            items.append(ObservationInterval(str(index), snapshot.records[0], start,
                                             start + timedelta(seconds=rng.randrange(30, 1800)), rng.randrange(1, 11)))
        datasets.append((f"synthetic_{size}", items))
    print(f"Python {platform.python_version()} / {platform.machine()}; seed=507+n; repeats={repeats}")
    print(f"Real snapshot SHA-256: {snapshot.metadata['sha256']}")
    print("dataset,algorithm,n,priority,count,median_ms")
    for label, items in datasets:
        for solver in (weighted_interval_schedule, earliest_finish_schedule):
            solver(items)
            samples = []
            for _ in range(repeats):
                started = perf_counter_ns()
                result = solver(items)
                samples.append(perf_counter_ns() - started)
            print(f"{label},{result.algorithm},{len(items)},{result.total_priority},{result.observation_count},{statistics.median(samples)/1e6:.4f}")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Compare weighted DP and earliest-finish scheduling.")
    parser.add_argument("--benchmark", action="store_true", help="run labelled real/synthetic measurements")
    parser.add_argument("--repeats", type=int, default=7)
    arguments = parser.parse_args()
    if arguments.benchmark:
        benchmark(arguments.repeats)
    else:
        parser.print_help()
