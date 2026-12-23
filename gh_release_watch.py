#!/usr/bin/env python3
"""Wait for named push workflows on one exact branch commit; never writes to GitHub."""
from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Callable

import gh_release_preflight as p
from gh_release_batch import api_factory, error_report


def wait_for_ci(repository: str, api: p.GitHub, *, required_workflows: list[str],
                branch: str | None = None, expected_head: str | None = None,
                timeout: int = 120, interval: int = 10,
                clock: Callable = time.monotonic, sleep: Callable = time.sleep) -> dict:
    repo = p.validate_repository(repository)
    p.validate_policy({"required_workflows": required_workflows})
    if not required_workflows:
        raise ValueError("Specify at least one required workflow.")
    if type(timeout) is not int or not 5 <= timeout <= 600:
        raise ValueError("timeout must be an integer between 5 and 600 seconds.")
    if type(interval) is not int or not 5 <= interval <= 60:
        raise ValueError("interval must be an integer between 5 and 60 seconds.")
    required = list(dict.fromkeys(required_workflows))
    base = "/repos/" + repo
    branch = p.validate_branch(branch if branch is not None else api.get(base).get("default_branch"))
    head = p.branch_head(api, base, branch)
    if expected_head is not None and p.validate_sha(expected_head) != head:
        raise p.ApiError("Selected branch does not match the expected commit SHA.")
    start = clock()
    deadline = start + timeout
    polls = 0
    pending = required
    runs = []
    def report(result, reason, code):
        return {"schema_version": "1", "tool_version": p.VERSION, "repository": repo, "branch": branch,
                "head_sha": head, "result": result, "reason": reason, "exit_code": code,
                "polls": polls, "required_workflows": required, "pending_workflows": pending, "runs": runs}
    while clock() < deadline:
        if p.branch_head(api, base, branch) != head:
            return report("error", "head_changed", 2)
        latest, runs, partial = p.current_workflows(api, repo, branch, head)
        polls += 1
        if p.branch_head(api, base, branch) != head:
            return report("error", "head_changed", 2)
        if partial:
            return report("error", "incomplete_workflow_page", 2)
        pending = []
        failed = []
        for name in required:
            matches = [r for r in latest.values() if r.get("name") == name]
            if any(r.get("status") == "completed" and r.get("conclusion") != "success" for r in matches):
                failed.append(name)
            elif not matches or any(r.get("status") != "completed" for r in matches):
                pending.append(name)
        if clock() >= deadline:
            break
        if failed:
            return report("fail", "required_workflow_unsuccessful", 1)
        if not pending:
            return report("pass", "required_workflows_succeeded", 0)
        sleep(min(interval, max(0, deadline - clock())))
    return report("timeout", "deadline_reached", 2)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repository")
    parser.add_argument("--require-workflow", action="append", required=True, metavar="NAME")
    parser.add_argument("--branch")
    parser.add_argument("--expected-head")
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--interval", type=int, default=10)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--version", action="version", version=p.VERSION)
    args = parser.parse_args(argv)
    try:
        report = wait_for_ci(args.repository, api_factory(), required_workflows=args.require_workflow,
                             branch=args.branch, expected_head=args.expected_head,
                             timeout=args.timeout, interval=args.interval)
    except (p.ApiError, ValueError, KeyError, TypeError, AttributeError) as exc:
        report = error_report(str(exc) if isinstance(exc, (p.ApiError, ValueError))
                              else "Unexpected GitHub response schema.")
        report["exit_code"] = 2
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=True))
    else:
        print(f'{report["result"].upper()}: {report.get("reason", report.get("error", {}).get("message"))}')
        for run in report.get("runs", []):
            print(f'  #{run["id"]} {run["name"]}: {p.clean(run["conclusion"] or run["status"])}')
    return report["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
