#!/usr/bin/env python3
"""Compare complete preflight snapshots offline; report regressions by stable check ID."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import gh_release_preflight as p
from gh_release_batch import error_report

SEVERITY = {"info": 0, "pass": 0, "warn": 1, "fail": 2}


def normalize(report: object) -> dict:
    if not isinstance(report, dict) or report.get("schema_version") != "1":
        raise ValueError("Expected a schema-version 1 complete inspection report.")
    if report.get("result") not in ("pass", "warn", "fail") or not isinstance(report.get("checks"), list):
        raise ValueError("Error and compact reports cannot be compared; use complete snapshots.")
    repo = p.validate_repository(report.get("repository"))
    branch = p.validate_branch(report.get("branch"))
    sha = p.validate_sha(report.get("head_sha"))
    phase = report.get("phase", "published")
    p.validate_phase(phase, False)
    checks = {}
    for check in report["checks"]:
        if not isinstance(check, dict) or not isinstance(check.get("id"), str) or not check["id"]:
            raise ValueError("Invalid check ID in snapshot.")
        if check["id"] in checks or check.get("status") not in SEVERITY:
            raise ValueError("Duplicate check ID or invalid check status.")
        checks[check["id"]] = check["status"]
    if not {"current_ci", "head_consistency"} <= checks.keys():
        raise ValueError("Snapshot is incomplete.")
    counts = {s: sum(value == s for value in checks.values()) for s in SEVERITY}
    result = "fail" if counts["fail"] else "warn" if counts["warn"] else "pass"
    if counts != report.get("counts") or result != report["result"]:
        raise ValueError("Snapshot counts or result are inconsistent.")
    return {"repository": repo, "branch": branch, "head_sha": sha, "phase": phase, "checks": checks}


def compare(old: object, new: object) -> dict:
    a, b = normalize(old), normalize(new)
    if (a["repository"].lower(), a["branch"], a["phase"]) != (b["repository"].lower(), b["branch"], b["phase"]):
        raise ValueError("Snapshots must refer to the same repository, branch and phase.")
    changes = []
    for key in sorted(a["checks"].keys() | b["checks"].keys()):
        before, after = a["checks"].get(key), b["checks"].get(key)
        if after is None:
            change = "removed"
        elif before is None:
            change = "regressed" if SEVERITY[after] else "added"
        elif SEVERITY[after] > SEVERITY[before]:
            change = "regressed"
        elif SEVERITY[after] < SEVERITY[before]:
            change = "improved"
        else:
            change = "unchanged"
        changes.append({"id": key, "before": before, "after": after, "change": change})
    counts = {s: sum(c["change"] == s for c in changes)
              for s in ("regressed", "improved", "unchanged", "added", "removed")}
    policy_changed = "policy" in old and "policy" in new and old["policy"] != new["policy"]
    code = 1 if counts["regressed"] or counts["removed"] or policy_changed else 0
    return {"schema_version": "1", "tool_version": p.VERSION, "repository": b["repository"],
            "branch": b["branch"], "phase": b["phase"], "old_head_sha": a["head_sha"],
            "new_head_sha": b["head_sha"], "result": "regression" if code else "no_regression",
            "exit_code": code, "policy_changed": policy_changed, "counts": counts, "changes": changes}


def snapshots(data: object) -> dict:
    if not isinstance(data, dict) or data.get("schema_version") != "1" or data.get("detail") != "full":
        raise ValueError("Batch comparison requires full schema-version 1 reports.")
    if not isinstance(data.get("repositories"), list) or not 1 <= len(data["repositories"]) <= 20:
        raise ValueError("Invalid batch repositories.")
    result = {}
    for item in data["repositories"]:
        if not isinstance(item, dict) or "report" not in item:
            raise ValueError("Batch contains an incomplete repository inspection.")
        repo = p.validate_repository(item.get("repository")).lower()
        if repo in result or normalize(item["report"])["repository"].lower() != repo:
            raise ValueError("Duplicate or inconsistent batch repository.")
        result[repo] = item["report"]
    return result


def compare_reports(old: object, new: object) -> dict:
    if not isinstance(old, dict) or not isinstance(new, dict):
        raise ValueError("Expected JSON snapshot objects.")
    if "repositories" not in old and "repositories" not in new:
        return compare(old, new)
    previous, current = snapshots(old), snapshots(new)
    if previous.keys() != current.keys():
        raise ValueError("Batch membership changed; compare the same repository portfolio.")
    results = [compare(previous[repo], current[repo]) for repo in sorted(previous)]
    code = max(r["exit_code"] for r in results)
    return {"schema_version": "1", "tool_version": p.VERSION, "repositories": results,
            "result": "regression" if code else "no_regression", "exit_code": code}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("old", type=Path)
    parser.add_argument("new", type=Path)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--version", action="version", version=p.VERSION)
    args = parser.parse_args(argv)
    try:
        report = compare_reports(p.load_json_file(args.old, "old snapshot", max_bytes=8*1024*1024),
                                 p.load_json_file(args.new, "new snapshot", max_bytes=8*1024*1024))
    except (ValueError, TypeError, AttributeError) as exc:
        report = error_report(str(exc) if isinstance(exc, ValueError) else "Invalid snapshot structure.")
        report["exit_code"] = 2
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=True))
    else:
        print(f'{report["result"].upper().replace("_", " ")}')
        if "error" in report:
            print(report["error"]["message"], file=sys.stderr)
        else:
            for item in report.get("repositories", [report]):
                print(f'{item["repository"]} ({item["branch"]})')
                if item["policy_changed"]:
                    print("  Policy changed; review requirements before accepting the snapshot.")
                for change in item["changes"]:
                    if change["change"] != "unchanged":
                        print(f'  {p.clean(change["id"])}: {change["before"]} -> {change["after"]} ({change["change"]})')
    return report["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
