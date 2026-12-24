"""End-to-end tests. Each invocation uses a new PostgreSQL container."""

import json
import subprocess

import pytest

from crescit import benchmark

pytestmark = pytest.mark.docker


def containers():
    return set(
        subprocess.check_output(
            ["docker", "ps", "-a", "--filter", "name=^/crescit-", "--format", "{{.Names}}"],
            text=True,
        ).splitlines()
    )


@pytest.fixture(autouse=True)
def check_cleanup():
    before = containers()
    yield
    assert containers() - before == set()


def test_two_table_fixture(manifest):
    report = benchmark(manifest, control=True)
    assert report["complete"], report.get("error")
    json.dumps(report)
    assert [s["rows"] for s in report["scales"]] == [500, 5000]
    for scale in report["scales"]:
        assert scale["result_rows"] == 1
        for name in ("changed", "control"):
            samples = scale[name]["samples"]
            assert [s["side"] for s in samples] == [
                "base",
                "candidate",
                "candidate",
                "base",
                "base",
                "candidate",
            ]
            assert all(s["explain"]["Plan"]["Actual Rows"] == 1 for s in samples)


def test_wrong_seed_count(manifest):
    manifest.with_name("seed.sql").write_text("INSERT INTO teams VALUES (1, %(team)s);")
    report = benchmark(manifest)
    assert not report["complete"]
    assert report["error"]["stage"] == "setup"
    assert "Expected 500 rows" in report["error"]["message"]


@pytest.mark.parametrize(
    "query, reason",
    [
        ("SELECT FROM WHERE", "SyntaxError"),
        ("SELECT 1; SELECT 2", "SyntaxError"),
        ("SELECT 0", "ValueError"),
        ("DELETE FROM tickets", "ReadOnlySqlTransaction"),
    ],
)
def test_invalid_candidate(manifest, query, reason):
    manifest.with_name("changed.sql").write_text(query)
    report = benchmark(manifest)
    assert not report["complete"]
    assert report["error"]["stage"] == "verify.candidate"
    assert report["error"]["kind"] == reason, report["error"]
    assert "changed" not in report["scales"][0]


def test_timeout_keeps_prior_measurements(manifest):
    manifest.write_text(
        manifest.read_text().replace("2000", "100").replace("expected_rows = 1", "")
    )
    manifest.with_name("changed.sql").write_text(
        "SELECT pg_sleep(CASE WHEN count(*) > 500 THEN 2 ELSE 0 END) FROM tickets"
    )
    report = benchmark(manifest)
    assert not report["complete"]
    assert report["error"]["stage"] == "changed.warmup.candidate"
    assert report["error"]["kind"] == "timeout"
    assert report["error"]["rows"] == 5000
    assert report["status"] == "regression"
    assert report["coverage"] == {"completed": [500], "missing": [5000]}
    assert report["scales"][1]["timeout_check"] == {
        "candidate_timeouts": 2,
        "base_recheck": "completed",
    }
    assert {"rows": 5000, "level": "regression", "rule": "candidate_timeout"} in report["findings"]
    assert len(report["scales"][0]["changed"]["samples"]) == 6
    assert "changed" not in report["scales"][1]


def test_total_budget_limits_setup(manifest):
    manifest.write_text(manifest.read_text().replace("total_timeout_s = 60", "total_timeout_s = 4"))
    seed = manifest.with_name("seed.sql")
    seed.write_text("SELECT pg_sleep(15);\n" + seed.read_text())
    report = benchmark(manifest)
    assert not report["complete"]
    assert report["error"]["kind"] == "timeout", report["error"]
    assert report["elapsed_seconds"] < 12


@pytest.mark.parametrize("side", ["base", "candidate"])
def test_timeout_during_verification(manifest, side):
    manifest.write_text(manifest.read_text().replace("2000", "100"))
    query = "base.sql" if side == "base" else "changed.sql"
    manifest.with_name(query).write_text("SELECT pg_sleep(2)")
    report = benchmark(manifest)
    assert not report["complete"]
    assert report["error"]["stage"] == f"verify.{side}"
    if side == "base":
        assert report["status"] == "incomplete"
        assert not report["findings"]
        assert "timeout_check" not in report["scales"][0]
    else:
        assert report["status"] == "regression"
        assert report["findings"][0]["rule"] == "candidate_timeout"
