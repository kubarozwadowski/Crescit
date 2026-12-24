"""Publish one advisory comment using only trusted code and validated data."""

from __future__ import annotations

import json
import os
import subprocess

from .pr_report import render, validate

MARKER = "<!-- crescit:review:v1 -->"


def api(endpoint, *, method="GET", body=None, paginate=False):
    args = ["gh", "api", endpoint, "--method", method]
    if paginate:
        args.extend(["--paginate", "--slurp"])
    if body is not None:
        args.extend(["--input", "-"])
    result = subprocess.run(
        args,
        check=False,
        input=json.dumps({"body": body}) if body else None,
        text=True,
        capture_output=True,
    )
    if result.returncode:
        if "HTTP 403" in result.stderr:
            raise PermissionError("PR comments are disabled for this token")
        raise RuntimeError(f"GitHub API failed for {method} {endpoint}")
    return json.loads(result.stdout)


def publish(repo, number, base_tip, report, artifact_url):
    root = f"repos/{repo}"
    thread = f"{root}/issues/{number}/comments"
    pages = api(thread + "?per_page=100", paginate=True)
    existing = next(
        (
            comment["id"]
            for page in pages
            for comment in page
            if comment["user"]["login"] == "github-actions[bot]"
            and comment["body"].startswith(MARKER + "\n")
        ),
        None,
    )
    if not existing and not report["queries"]:
        return
    body = f"{MARKER}\n{render(report)}\n\n[Download JSON report]({artifact_url})"
    if len(body) > 60_000:
        raise ValueError("PR comment too long")
    # Check again immediately before the write, including on manual reruns.
    current = api(f"{root}/pulls/{number}")
    if (
        current["state"] != "open"
        or current["head"]["repo"]["full_name"] != repo
        or current["head"]["sha"] != report["head"]
        or current["base"]["sha"] != base_tip
    ):
        print("Skipping a stale or ineligible review")
        return
    if existing:
        api(f"{root}/issues/comments/{existing}", method="PATCH", body=body)
    else:
        api(thread, method="POST", body=body)


def main():
    env = os.environ
    report = validate(env["REVIEW"], env["MERGE_BASE"], env["PR_HEAD"])
    repo = env["GITHUB_REPOSITORY"]
    run = int(env["GITHUB_RUN_ID"])
    artifact = int(env["ARTIFACT_ID"])
    url = f"{env['GITHUB_SERVER_URL']}/{repo}/actions/runs/{run}/artifacts/{artifact}"
    try:
        publish(repo, int(env["PR_NUMBER"]), env["BASE_TIP"], report, url)
    except PermissionError:
        print("::warning::Cannot post a PR comment. See the job summary and JSON artifact.")


if __name__ == "__main__":
    main()
