"""Exercise PR comparison, data boundaries and comment updates without GitHub."""

import json
import shutil
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

from scripts import pr_benchmark as runner
from scripts import pr_comment as comments
from scripts import pr_report as public

ROOT = Path(__file__).resolve().parents[1]
QUERY = "examples/tickets/base.sql"
REPO = "owner/project"
BASE = "a" * 40
HEAD = "b" * 40


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def commit():
    git("add", ".")
    git("-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "test")
    return git("rev-parse", "HEAD")


@pytest.fixture
def repo(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    shutil.copytree(ROOT / "examples/tickets", Path(QUERY).parent)
    Path(".github").mkdir()
    shutil.copy(ROOT / ".github/crescit.toml", ".github")
    git("init", "-q")
    return commit()


def revisions(base):
    head = commit()
    git("checkout", "-q", "--detach", base)
    return base, head


@pytest.mark.docker
def test_review_uses_merge_base_and_emits_public_report(repo, monkeypatch):
    original = Path(QUERY).read_text()
    Path(QUERY).write_text(Path(QUERY).with_name("changed.sql").read_text())
    Path("untracked.sql").write_text("unrelated")
    base, head = revisions(repo)
    # Target advances independently after the branch was cut.
    Path(QUERY).write_text("SELECT 0")
    commit()
    assert git("merge-base", "HEAD", head) == repo
    for name, value in {
        "PR_HEAD": head,
        "MERGE_BASE": base,
        "GITHUB_STEP_SUMMARY": "summary",
        "GITHUB_OUTPUT": "output",
    }.items():
        monkeypatch.setenv(name, value)
    runner.main()
    text = Path("crescit-review.json").read_text().strip()
    assert Path("output").read_text() == "report=" + text + "\n"
    report = public.validate(text, base, head)
    assert list(report["queries"]) == [QUERY]
    result = report["queries"][QUERY]
    assert all(s["covered"] and s["control_ms"] for s in result["scales"])
    assert "2/2 scales covered" in Path("summary").read_text()
    assert all(
        secret not in text for secret in ("O'Reilly", "params", "Filter", original, "samples")
    )


@pytest.mark.parametrize("file", ["schema.sql", "seed.sql", "crescit.toml"])
def test_pr_cannot_change_setup(repo, file, monkeypatch):
    Path(QUERY).write_text("SELECT 1")
    Path(QUERY).with_name(file).write_text("unused")
    mock = Mock()
    monkeypatch.setattr(runner, "benchmark", mock)
    report = runner.review(*revisions(repo))
    assert report["queries"][QUERY] == {"status": "setup_changed"}
    mock.assert_not_called()


def test_skip_unsupported_new_removed_and_unrelated(repo):
    Path("another.sql").write_text("SELECT 1")
    assert not runner.review(*revisions(repo))["queries"]
    Path(QUERY).unlink()
    base, removed = revisions(repo)
    assert runner.review(base, removed)["queries"][QUERY]["status"] == "removed"
    assert runner.review(removed, base)["queries"][QUERY]["status"] == "unpaired"
    Path(QUERY).write_text("DELETE FROM tickets")
    assert runner.review(*revisions(repo))["queries"][QUERY]["status"] == "unsupported"
    Path(QUERY).unlink()
    Path(QUERY).symlink_to("changed.sql")
    assert runner.review(*revisions(repo))["queries"][QUERY]["status"] == "unsupported"


@pytest.fixture
def report():
    def stats(ms, plan):
        return {"ms": ms, "plan": [plan], "blocks": dict.fromkeys(public.BLOCKS, 0)}

    first = {
        "rows": 500,
        "covered": True,
        "findings": ["latency_ms"],
        "measurements": {"base": stats(10, "Index Scan"), "candidate": stats(35, "Seq Scan")},
        "control_ms": {"base": 10, "candidate": 10},
    }
    last = {"rows": 5000, "covered": False, "findings": []}
    result = {"status": "incomplete", "scales": [first, last]}
    return {"version": 1, "merge_base": BASE, "head": HEAD, "queries": {QUERY: result}}


def test_partial_regression_remains_visible(report):
    text = public.render(public.validate(json.dumps(report), BASE, HEAD))
    for part in (
        "First regression at **500 rows**",
        "1/2",
        "Index Scan → Seq Scan",
        "+25.0000 (+250.0%)",
        "Incomplete",
    ):
        assert part in text
    query = report["queries"][QUERY]
    query["status"] = "regression"
    query["scales"][1]["findings"] = ["candidate_timeout"]
    assert "Confirmed timeout" in public.render(public.validate(json.dumps(report), BASE, HEAD))


@pytest.mark.parametrize(
    "key,value",
    [
        ("head", "c" * 40),
        ("merge_base", HEAD),
        ("version", 2),
        ("queries", {"other.sql": {}}),
        ("raw_plan", {}),
        ("queries", []),
    ],
)
def test_reject_untrusted_report_fields(report, key, value):
    report[key] = value
    with pytest.raises(ValueError):
        public.validate(json.dumps(report), BASE, HEAD)


def test_reject_oversize_inconsistent_or_unsafe_data(report):
    with pytest.raises(ValueError):
        public.validate(" " * public.MAX_BYTES + "{}", BASE, HEAD)
    query = report["queries"][QUERY]
    query["status"] = "pass"
    with pytest.raises(ValueError):
        public.validate(json.dumps(report), BASE, HEAD)
    query["status"] = "incomplete"
    stats = query["scales"][0]["measurements"]["candidate"]
    for key, value in [("ms", float("nan")), ("plan", ["@someone"]), ("sql", "SELECT 1")]:
        old = stats.copy()
        stats[key] = value
        with pytest.raises(ValueError):
            public.validate(json.dumps(report), BASE, HEAD)
        stats.clear()
        stats.update(old)


def test_comment_create_update_and_revert(report, monkeypatch):
    thread = f"repos/{REPO}/issues/7/comments"
    pr = {
        "state": "open",
        "head": {"repo": {"full_name": REPO}, "sha": HEAD},
        "base": {"sha": BASE},
    }
    fake = {"id": 9, "user": {"login": "someone"}, "body": comments.MARKER + "\n"}
    bot = {"id": 12, "user": {"login": "github-actions[bot]"}, "body": comments.MARKER + "\n"}
    api = Mock(side_effect=[[[fake]], pr, {}, [[fake], [bot]], pr, {}])
    monkeypatch.setattr(comments, "api", api)
    comments.publish(REPO, 7, BASE, report, "https://example.org/report")
    report["queries"] = {}
    comments.publish(REPO, 7, BASE, report, "https://example.org/fix")
    add, update = api.call_args_list[2::3]
    assert add.args == (thread,) and add.kwargs["method"] == "POST"
    assert "https://example.org/report" in add.kwargs["body"]
    assert update.args == (f"repos/{REPO}/issues/comments/12",)
    assert update.kwargs["method"] == "PATCH"
    assert "No tracked SQL changes" in update.kwargs["body"]


@pytest.mark.parametrize("repo,sha", [(REPO, BASE), ("fork/project", HEAD)])
def test_skip_forks_and_stale_reviews(report, monkeypatch, repo, sha):
    current = {
        "state": "open",
        "head": {"repo": {"full_name": repo}, "sha": sha},
        "base": {"sha": BASE},
    }
    api = Mock(side_effect=[[], current])
    monkeypatch.setattr(comments, "api", api)
    comments.publish(REPO, 7, BASE, report, "url")
    assert api.call_count == 2


def test_review_only_publishes_diagnostic_codes(report):
    raw = {
        "requested_scales": [500, 5000],
        "coverage": {"completed": [500]},
        "status": "incomplete",
        "findings": [{"rule": "latency_ms", "rows": 500}],
        "scales": [
            {
                "rows": 500,
                "diagnostics": [{"rule": "index_access_lost", "relation": "private_table"}],
                "control": {"median_ms": {"base": 10, "candidate": 10}},
                "changed": {
                    "median_ms": {"base": 10, "candidate": 35},
                    "median_blocks": dict.fromkeys(public.SIDES, dict.fromkeys(public.BLOCKS, 0)),
                    "samples": [
                        {"side": side, "explain": {"Plan": {"Node Type": node}}}
                        for side, node in [("base", "Index Scan"), ("candidate", "Seq Scan")]
                    ],
                },
            }
        ],
    }
    report["queries"][QUERY] = runner.public_result(raw)
    data = json.dumps(report)
    assert "private_table" not in data
    text = public.render(public.validate(data, BASE, HEAD))
    assert "**500 rows** · Indexed access changed" in text


@pytest.mark.parametrize("notes", [["@someone"], ["temp_writes"], ["index_access_lost"] * 2])
def test_reject_unknown_unrelated_or_duplicate_diagnostics(report, notes):
    report["queries"][QUERY]["scales"][0]["diagnostics"] = notes
    with pytest.raises(ValueError):
        public.validate(json.dumps(report), BASE, HEAD)
