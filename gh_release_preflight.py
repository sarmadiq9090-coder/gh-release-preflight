#!/usr/bin/env python3
"""Read-only GitHub release diagnostics for humans and coding agents."""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import asdict, dataclass
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

VERSION = "0.1.0"
API = "https://api.github.com"
REPO_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9_.-]+\Z")
SHA_RE = re.compile(r"[0-9a-fA-F]{40}\Z")
CHECKSUM_RE = re.compile(r"(?i)(?:sha(?:256|512)(?:sums?)?|checksums?)(?:[._-]|$)|\.(?:sha256|sha512)$")


class ApiError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class NoRedirect(HTTPRedirectHandler):
    """Never forward authorization to a redirect destination."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class GitHub:
    def __init__(self, token: str | None = None, timeout: float = 15):
        self.timeout = timeout
        self.opener = build_opener(NoRedirect())
        self.headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": f"gh-release-preflight/{VERSION}",
        }
        if token:
            self.headers["Authorization"] = "Bearer " + token

    def get(self, path: str, **params):
        # Paths are assembled internally from validated or quoted components.
        if not path.startswith("/repos/") or "?" in path or "#" in path:
            raise ValueError("Invalid API path")
        url = API + path + ("?" + urlencode(params) if params else "")
        request = Request(url, headers=self.headers, method="GET")
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                # Bound response size; do not log remote response bodies or tokens.
                raw = response.read(8 * 1024 * 1024 + 1)
                if len(raw) > 8 * 1024 * 1024:
                    raise ApiError("GitHub response exceeded the 8 MiB safety limit.")
                try:
                    return json.loads(raw)
                except (ValueError, UnicodeError) as exc:
                    raise ApiError("GitHub returned invalid JSON.") from exc
        except HTTPError as exc:
            hints = {
                401: "Authentication failed. Check the token.",
                403: "Access denied or rate limited. Check read permissions and rate limits.",
                404: "Resource not found or not accessible.",
                429: "Rate limited. Retry later.",
            }
            message = hints.get(exc.code, "GitHub returned an unexpected HTTP error.")
            raise ApiError(f"HTTP {exc.code}: {message}", exc.code) from None
        except (URLError, TimeoutError, OSError):
            raise ApiError("Network request failed. Check connectivity and retry.") from None


@dataclass
class Check:
    id: str
    status: str  # pass, fail, warn, info
    summary: str
    next_action: str
    evidence: dict


def clean(value) -> str:
    """Keep untrusted labels single-line and safe for terminal output."""
    return "".join(ch if ch.isprintable() else "?" for ch in str(value))[:200]


def inspect(repo: str, api: GitHub) -> dict:
    if not REPO_RE.fullmatch(repo) or any(p in {".", ".."} for p in repo.split("/")):
        raise ValueError("Expected a GitHub repository in OWNER/REPO format.")
    base = "/repos/" + repo
    metadata = api.get(base)
    branch = metadata.get("default_branch")
    if not isinstance(branch, str) or not branch:
        raise ApiError("Repository default branch could not be determined.")
    branch = branch[:1024]
    try:
        head = api.get(base + "/commits/" + quote(branch, safe=""))["sha"]
    except ApiError as exc:
        if exc.status in (404, 409):
            raise ApiError("Default branch is empty or unavailable.", exc.status) from None
        raise
    if not isinstance(head, str) or not SHA_RE.fullmatch(head):
        raise ApiError("GitHub did not return a valid head commit SHA.")
    checks: list[Check] = []

    runs_data = api.get(base + "/actions/runs", branch=branch, event="push",
                        head_sha=head, per_page=100)
    runs = runs_data["workflow_runs"]
    latest = {}
    for run in runs:
        # Never mistake stale or scheduled checks for the current commit's CI.
        if run.get("head_sha") != head or run.get("event") != "push":
            continue
        key = run.get("workflow_id")
        if key is None:
            key = run["id"]
        old = latest.get(key)
        if old is None or (run.get("created_at", ""), run["id"], run.get("run_attempt", 1)) > (
                old.get("created_at", ""), old["id"], old.get("run_attempt", 1)):
            latest[key] = run
    evidence_runs = [{
        "id": run["id"], "name": clean(run.get("name", "")),
        "status": clean(run.get("status", "")), "conclusion": run.get("conclusion"),
    } for run in sorted(latest.values(), key=lambda r: r["id"])]
    blockers = [r for r in evidence_runs if r["status"] != "completed" or
                r["conclusion"] not in {"success", "skipped", "neutral"}]
    successes = sum(r["status"] == "completed" and r["conclusion"] == "success"
                    for r in evidence_runs)
    partial = runs_data.get("total_count", len(runs)) > len(runs)
    if blockers:
        ci_status, ci_summary = "fail", "Current commit has unsuccessful or unfinished push workflows."
    elif not successes:
        ci_status, ci_summary = "warn", "No successful push workflow was found for the current commit."
    elif partial:
        ci_status, ci_summary = "warn", "Observed workflows passed, but the first page is incomplete."
    elif any(r["conclusion"] != "success" for r in evidence_runs):
        ci_status, ci_summary = "warn", "Successful workflows coexist with skipped or neutral workflows."
    else:
        ci_status, ci_summary = "pass", "All observed current-commit push workflows succeeded."
    checks.append(Check("current_ci", ci_status, ci_summary,
                        "Review required checks and failed or missing workflows." if ci_status != "pass"
                        else "Confirm repository-specific release gates before publishing.",
                        {"head_sha": head, "runs": evidence_runs, "partial": partial}))

    try:
        release = api.get(base + "/releases/latest")
    except ApiError as exc:
        if exc.status != 404:
            raise
        release = None
    if release is None:
        checks.append(Check("latest_release", "warn", "No accessible stable GitHub release was found.",
                            "Verify release visibility or publish the first stable release when ready.", {}))
    else:
        assets = release.get("assets", [])
        names = [clean(a.get("name", "")) for a in assets]
        uploaded = [a for a in assets if a.get("state") == "uploaded" and a.get("size", 0) > 0]
        checksum = [clean(a.get("name", "")) for a in uploaded
                    if CHECKSUM_RE.search(str(a.get("name", "")))]
        checks.append(Check("latest_release", "pass", "A stable release is available.",
                            "Confirm its version is the intended release.",
                            {"tag": clean(release.get("tag_name", "")),
                             "published_at": release.get("published_at")}))
        checks.append(Check("release_assets", "pass" if uploaded else "warn",
                            "Non-empty uploaded assets found." if uploaded else
                            "No non-empty uploaded release assets found.",
                            "Check installation packages and expected platform coverage.",
                            {"asset_names": names, "uploaded_count": len(uploaded)}))
        checks.append(Check("checksum_presence", "pass" if checksum else "warn",
                            "Checksum-named assets found; contents have NOT been verified." if checksum
                            else "No checksum-named asset found.",
                            "Download trusted assets and verify their hashes independently.",
                            {"candidate_assets": checksum, "verified": False}))

    pulls = api.get(base + "/pulls", state="open", per_page=100)
    checks.append(Check("open_pull_requests", "info", f"{len(pulls)}"
                        + ("+" if len(pulls) == 100 else "") + " open pull request(s) observed.",
                        "Review relevant PRs; open PRs alone are not release blockers.",
                        {"observed_count": len(pulls), "may_be_truncated": len(pulls) == 100,
                         "numbers": [p["number"] for p in pulls]}))

    counts = {s: sum(check.status == s for check in checks) for s in ("pass", "fail", "warn", "info")}
    return {"schema_version": "1", "tool_version": VERSION, "repository": repo,
            "branch": clean(branch), "head_sha": head, "counts": counts,
            "checks": [asdict(c) for c in checks],
            "result": "fail" if counts["fail"] else "warn" if counts["warn"] else "pass"}


def print_report(report: dict) -> None:
    print(f'{report["repository"]} @ {report["branch"]} ({report["head_sha"][:12]})')
    for check in report["checks"]:
        print(f'[{check["status"].upper():4}] {check["id"]}: {check["summary"]}')
        print(f'       Next: {check["next_action"]}')
        if check["id"] == "latest_release" and check["evidence"].get("tag"):
            print("       Tag: " + check["evidence"]["tag"])
        if check["id"] == "current_ci":
            for run in check["evidence"]["runs"]:
                print(f'       #{run["id"]} {run["name"]}: '
                      f'{run["conclusion"] or run["status"]}')
    print("Result: " + report["result"].upper())


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repository", help="GitHub repository, OWNER/REPO")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON only.")
    parser.add_argument("--strict", action="store_true", help="Treat warnings as exit code 1.")
    parser.add_argument("--version", action="version", version=VERSION)
    args = parser.parse_args(argv)
    try:
        api = GitHub(os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN"))
        report = inspect(args.repository, api)
    except (ApiError, ValueError, KeyError, TypeError, AttributeError) as exc:
        message = str(exc) if isinstance(exc, (ApiError, ValueError)) else "Unexpected GitHub response schema."
        if args.json:
            print(json.dumps({"schema_version": "1", "tool_version": VERSION,
                              "result": "error", "error": {"message": message}}, ensure_ascii=True))
        else:
            print("Error: " + message, file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=True))
    else:
        print_report(report)
    return int(report["result"] == "fail" or (args.strict and report["result"] == "warn"))


if __name__ == "__main__":
    sys.exit(main())
