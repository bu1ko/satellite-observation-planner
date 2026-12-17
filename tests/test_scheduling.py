"""Discriminating checks: optimal weights, cardinality, boundaries, and reconstruction."""

import random

import pytest

from scheduling import earliest_finish_schedule, exhaustive_schedule, weighted_interval_schedule

SOLVERS = [weighted_interval_schedule, earliest_finish_schedule, exhaustive_schedule]


def test_greedy_is_not_weight_optimal(interval):
    items = [interval("A", 0, 2, 2), interval("B", 2, 4, 2), interval("C", 0, 4, 9)]
    dp, greedy = weighted_interval_schedule(items), earliest_finish_schedule(items)
    assert [i.interval_id for i in dp.intervals] == ["C"]
    assert dp.total_priority == 9
    assert [i.interval_id for i in greedy.intervals] == ["A", "B"]
    assert greedy.total_priority == 4


@pytest.mark.parametrize("solver", SOLVERS)
def test_empty_input(solver):
    result = solver([])
    assert result.total_priority == result.observation_count == 0


@pytest.mark.parametrize("solver", SOLVERS)
def test_adjacency_is_compatible_and_input_is_not_modified(solver, interval):
    items = [interval("B", 2, 3, 2), interval("A", 0, 2, 1)]
    assert [i.interval_id for i in solver(items).intervals] == ["A", "B"]
    assert items[0].interval_id == "B"


def test_nested_intervals_and_predecessor_reconstruction(interval):
    items = [interval("outer", 0, 10, 8), interval("inner1", 1, 2, 5),
             interval("inner2", 2, 3, 5), interval("later", 10, 11, 4)]
    result = weighted_interval_schedule(items)
    assert result.total_priority == 14
    assert [i.interval_id for i in result.intervals] == ["inner1", "inner2", "later"]


def test_ties_are_deterministic_and_zero_weight_is_skipped_by_dp(interval):
    tied = [interval("B", 0, 2, 3), interval("A", 0, 2, 3)]
    assert weighted_interval_schedule(tied).intervals == (tied[1],)
    assert weighted_interval_schedule(reversed(tied)).intervals == (tied[1],)
    assert weighted_interval_schedule([interval("zero", 2, 3, 0)]).intervals == ()


@pytest.mark.parametrize("solver", SOLVERS)
def test_duplicate_ids_rejected(solver, interval):
    with pytest.raises(ValueError, match="Duplicate"):
        solver([interval("same", 0, 1, 1), interval("same", 1, 2, 2)])


def test_exhaustive_guard(interval):
    with pytest.raises(ValueError, match="18"):
        exhaustive_schedule([interval(str(i), i, i + 1, 1) for i in range(19)])


def test_seeded_random_inputs_against_independent_subset_oracle(interval):
    rng = random.Random(507)
    for _ in range(120):
        items = []
        for index in range(rng.randrange(1, 11)):
            start = rng.randrange(20)
            items.append(interval(str(index), start, start + rng.randrange(1, 10), rng.randrange(11)))
        rng.shuffle(items)
        dp, greedy = weighted_interval_schedule(items), earliest_finish_schedule(items)
        assert dp.total_priority == exhaustive_schedule(items).total_priority
        assert greedy.observation_count == exhaustive_schedule(items, "count").observation_count
        for result in (dp, greedy):
            assert set(result.intervals).issubset(set(items))
            assert len({i.interval_id for i in result.intervals}) == result.observation_count
            assert all(a.end <= b.start for a, b in zip(result.intervals, result.intervals[1:]))
