#!/usr/bin/env python3
"""Bounded multi-repository release inspection with compact agent-friendly reports."""
from __future__ import annotations

import argparse
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

import gh_release_preflight as preflight

MAX_REPOSITORIES = 20
MAX_JOBS = 4


def validate_entries(entries: object) -> list[dict]:
    if not isinstance(entries, list) or not 1 <= len(entries) <= MAX_REPOSITORIES:
        raise ValueError(f"Provide between 1 and {MAX_REPOSITORIES} repository entries.")
    seen = set()
    normalized = []
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) - {"repository", "policy"} or "repository" not in entry:
            raise ValueError("Each entry must contain a repository and optional inline policy.")
        repo = preflight.validate_repository(entry["repository"])
        if repo.lower() in seen:
            raise ValueError("Duplicate repository in batch.")
        seen.add(repo.lower())
        policy = preflight.validate_policy(entry.get("policy", {}))
        normalized.append({"repository": repo, "policy": policy})
    return normalized


def error_report(message: str) -> dict:
    return {"schema_version": "1", "tool_version": preflight.VERSION,
            "result": "error", "error": {"message": message}}


def api_factory() -> preflight.GitHub:
    return preflight.GitHub(os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN"))


def inspect_entry(entry: dict, make_api: Callable, *, strict: bool = False,
                  full: bool = False) -> dict:
    repo, policy = entry["repository"], entry["policy"]
    try:
        report = preflight.inspect(
            repo, make_api(),
            expected_tag=policy.get("expected_tag"),
            required_workflows=tuple(policy.get("required_workflows", [])),
            required_assets=tuple(policy.get("required_assets", [])),
            required_checks=tuple(policy.get("required_checks", [])),
            require_release_head=policy.get("require_release_head", False),
            require_immutable_release=policy.get("require_immutable_release", False),
            phase=policy.get("phase", "published"), branch=policy.get("branch"), expected_head=policy.get("expected_head"),
        )
    except (preflight.ApiError, ValueError, KeyError, TypeError, AttributeError) as exc:
        message = str(exc) if isinstance(exc, (preflight.ApiError, ValueError)) else "Unexpected GitHub response schema."
        report = error_report(message)
    result = report["result"]
    exit_code = 2 if result == "error" else int(
        result == "fail" or (result == "warn" and (strict or policy.get("strict", False))))
    item = {"repository": repo, "result": result, "exit_code": exit_code}
    if result == "error":
        item["error"] = report["error"]
    elif full:
        item["report"] = report
    else:
        item["head_sha"] = report["head_sha"]
        item["counts"] = report["counts"]
        latest = next((c for c in report["checks"] if c["id"] == "latest_release"), None)
        item["release_tag"] = latest["evidence"].get("tag") if latest else None
        item["findings"] = []
        for check in report["checks"]:
            if check["status"] not in {"fail", "warn"}:
                continue
            finding = {key: check[key] for key in ("id", "status", "summary", "next_action")}
            evidence = check["evidence"]
            links = [evidence["url"]] if evidence.get("url") else []
            if check["id"] == "current_ci":
                links.extend(run["url"] for run in evidence["runs"]
                             if run.get("url") and (run["status"] != "completed" or run["conclusion"] != "success"))
            finding["evidence_links"] = list(dict.fromkeys(links))
            item["findings"].append(finding)
    return item


def inspect_many(entries: object, *, jobs: int = 2, strict: bool = False, full: bool = False,
                 make_api: Callable = api_factory) -> dict:
    entries = validate_entries(entries)
    if not isinstance(jobs, int) or isinstance(jobs, bool) or not 1 <= jobs <= MAX_JOBS:
        raise ValueError(f"jobs must be between 1 and {MAX_JOBS}.")
    if not isinstance(strict, bool) or not isinstance(full, bool):
        raise ValueError("strict and full must be boolean.")
    def worker(entry):
        return inspect_entry(entry, make_api, strict=strict, full=full)

    # Preserve input order; each worker has an independent HTTPS client.
    with ThreadPoolExecutor(max_workers=min(jobs, len(entries))) as pool:
        items = list(pool.map(worker, entries))
    counts = {state: sum(item["result"] == state for item in items)
              for state in ("pass", "warn", "fail", "error")}
    result = next(state for state in ("error", "fail", "warn", "pass") if counts[state])
    return {"schema_version": "1", "tool_version": preflight.VERSION, "result": result,
            "exit_code": max(item["exit_code"] for item in items),
            "detail": "full" if full else "summary", "counts": counts, "repositories": items}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repositories", nargs="*", help="One or more OWNER/REPO names.")
    parser.add_argument("--manifest", type=Path, help="JSON file with repository entries and inline policies.")
    parser.add_argument("--policy", type=Path, help="Shared local policy for positional repositories.")
    parser.add_argument("--jobs", type=int, default=2, help=f"Parallel requests (1-{MAX_JOBS}, default 2).")
    parser.add_argument("--strict", action="store_true", help="Treat warnings as exit code 1.")
    parser.add_argument("--json", action="store_true", help="Emit a single JSON report.")
    parser.add_argument("--full", action="store_true", help="Include full evidence in JSON; default is compact.")
    parser.add_argument("--version", action="version", version=preflight.VERSION)
    args = parser.parse_args(argv)
    try:
        if args.manifest:
            if args.repositories or args.policy:
                raise ValueError("Use either --manifest or positional repositories with an optional --policy.")
            manifest = preflight.load_json_file(args.manifest, "batch manifest")
            if not isinstance(manifest, dict) or set(manifest) != {"repositories"}:
                raise ValueError("Batch manifest must contain exactly the repositories array.")
            entries = manifest["repositories"]
        else:
            policy = preflight.load_policy(args.policy) if args.policy else {}
            entries = [{"repository": repo, "policy": policy} for repo in args.repositories]
        report = inspect_many(entries, jobs=args.jobs, strict=args.strict, full=args.full)
    except ValueError as exc:
        if args.json:
            print(json.dumps(error_report(str(exc)), ensure_ascii=True))
        else:
            print("Error: " + str(exc), file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=True))
    else:
        for item in report["repositories"]:
            print(f'{item["result"].upper():5}  {item["repository"]}  (exit {item["exit_code"]})')
            for finding in item.get("findings", []):
                print(f'       [{finding["status"].upper()}] {finding["id"]}: {finding["summary"]}')
            if item.get("error"):
                print("       " + item["error"]["message"])
            if item.get("report"):
                preflight.print_report(item["report"])
        print("Result: " + report["result"].upper())
    return report["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
