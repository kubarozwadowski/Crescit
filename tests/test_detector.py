"""Replay local measurements and exercise boundary cases without Docker."""

import json
from pathlib import Path
from time import monotonic
from unittest.mock import MagicMock

import psycopg
import pytest

from crescit.config import Thresholds, load_fixture
from crescit.detector import latency
from crescit.engine import _trial_with_timeout_check

LIMITS = Thresholds()


def test_replay_order_history():
    # Real PostgreSQL execution times, in matching pair order on each side.
    path = Path(__file__).parent / "fixtures/order_history_ms.json"
    observations = json.loads(path.read_text())
    assert len(observations) == 120  # 2 directions x 10 runs x 3 scales x 2 trials
    assert len({(r["run"], r["case"], r["rows"]) for r in observations}) == 120
    for record in observations:
        assert len(record["base"]) == len(record["candidate"]) == 6
        trial = latency(record["base"], record["candidate"], LIMITS)
        assert not trial["noise_reasons"], record
        expected = record["case"] == "slower" and record["rows"] == 1_000_000
        assert trial["regression"] is expected, record
        if record["case"] == "faster" and record["rows"] == 1_000_000:
            assert trial["delta_ms"] < 0


def test_isolated_outlier_does_not_change_the_verdict():
    trial = latency([50] * 6, [50, 51, 52, 50, 500, 50], LIMITS)
    assert not trial["noise_reasons"]
    assert not trial["regression"]
    assert trial["pairs_over_threshold"] == 1
    assert trial["mad_ms"]["candidate"] == 0.5


def test_split_pairs_cannot_confirm_a_median_regression():
    trial = latency([40] * 6, [49, 51, 49, 51, 49, 51], LIMITS)
    assert trial["delta_ms"] == 10
    assert trial["pairs_over_threshold"] == 3
    assert trial["noise_reasons"]
    assert not trial["regression"]


def test_scatter_can_prevent_a_false_pass_even_if_all_pairs_agree():
    trial = latency([20, 40, 60] * 2, [20, 40, 60] * 2, LIMITS)
    assert trial["pairs_over_threshold"] == 0
    assert len(trial["noise_reasons"]) == 2


def test_absolute_noise_floor_ignores_microsecond_jitter():
    trial = latency([0, 0.001, 0.003] * 2, [0, 0.008, 0.020] * 2, LIMITS)
    assert not trial["regression"]
    assert not trial["noise_reasons"]


def test_configurable_mad_limit():
    times = [12, 20, 28] * 2
    trial = latency([5] * 6, times, LIMITS)
    assert trial["noise_reasons"] and not trial["regression"]
    assert latency([5] * 6, times, Thresholds(max_mad_percent=50))["regression"]


@pytest.mark.parametrize("base, candidate", [([], []), ([1], []), ([2], [3, 4])])
def test_incomplete_pairs_are_rejected(base, candidate):
    with pytest.raises(ValueError, match="pair"):
        latency(base, candidate, LIMITS)


def timeout():
    return psycopg.errors.QueryCanceled(
        info={ord("M"): b"canceling statement due to statement timeout"}
    )


@pytest.mark.parametrize("scenario", ["transient", "baseline", "budget", "cancelled"])
def test_no_false_timeout_confirmation(manifest, scenario):
    fixture = load_fixture(manifest)
    reader = MagicMock()
    original = MagicMock(rowcount=1)
    first = psycopg.errors.QueryCanceled() if scenario == "cancelled" else timeout()
    retry = timeout() if scenario == "baseline" else original
    reader.execute.side_effect = [None, original, first, retry, original]
    result = {}
    deadline = monotonic() + (1 if scenario == "budget" else 60)
    with pytest.raises(psycopg.errors.QueryCanceled):
        _trial_with_timeout_check(reader, fixture, deadline, False, result)
    if scenario == "cancelled":
        assert "timeout_check" not in result
        assert reader.execute.call_count == 3
        return
    check = result["timeout_check"]
    assert check["candidate_timeouts"] == 1
    if scenario == "budget":
        assert check["base_recheck"] == "skipped"
        assert reader.execute.call_count == 3
    elif scenario == "baseline":
        assert check["base_recheck"] == "timeout"
        assert reader.execute.call_count == 4
    else:
        assert check["reason"] == "candidate completed on retry"
        assert reader.execute.call_count == 5
