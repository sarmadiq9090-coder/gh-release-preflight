#!/usr/bin/env python3
"""Read-only GitHub release diagnostics for humans and coding agents."""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import http.client
import json
import os
import re
import sys
import stat
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

VERSION = "0.3.0"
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
            if not token.isascii() or not token.isprintable() or any(c.isspace() for c in token):
                raise ApiError("Authentication token contains invalid characters.")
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
                except (ValueError, UnicodeError, RecursionError) as exc:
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
        except (URLError, TimeoutError, OSError, http.client.HTTPException):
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


def resolve_tag_commit(api: GitHub, base: str, tag: str) -> str:
    """Resolve an exact tag ref, peeling annotated tags without trusting remote URLs."""
    if not isinstance(tag, str) or any(part in {"", ".", ".."} for part in tag.split("/")):
        raise ApiError("Invalid release tag.")
    obj = api.get(base + "/git/ref/tags/" + quote(tag, safe="/"))["object"]
    for _ in range(6):
        sha = obj.get("sha")
        if not isinstance(sha, str) or not SHA_RE.fullmatch(sha):
            raise ApiError("Invalid Git object SHA during tag resolution.")
        if obj.get("type") == "commit":
            return sha
        if obj.get("type") != "tag":
            break
        obj = api.get(base + "/git/tags/" + sha)["object"]
    raise ApiError("Release tag did not resolve to a commit within the resolution limit.")


def verify_local_asset(asset: dict, directory: Path) -> dict:
    """Hash only the named local file; never download or follow an asset URL."""
    name = asset.get("name", "")
    result = {"name": clean(name), "status": "fail"}
    digest = asset.get("digest")
    if not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest):
        return {**result, "reason": "missing_sha256_digest"}
    if not isinstance(name, str) or name in {"", ".", ".."} or any(c in name for c in ("/", "\\", ":")):
        return {**result, "reason": "unsafe_asset_name"}
    try:
        path = directory / name
        expected_size = asset["size"]
        if not isinstance(expected_size, int) or isinstance(expected_size, bool) or expected_size <= 0:
            return {**result, "reason": "invalid_asset_size"}
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode) or path.resolve().parent != directory:
            return {**result, "reason": "missing_or_unsafe_local_file"}
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as source:
            opened = os.fstat(source.fileno())
            if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
                return {**result, "reason": "local_file_changed"}
            if opened.st_size != expected_size:
                return {**result, "reason": "size_mismatch"}
            hasher = hashlib.sha256()
            remaining = expected_size
            while remaining:
                block = source.read(min(remaining, 1024 * 1024))
                if not block:
                    return {**result, "reason": "local_file_changed"}
                hasher.update(block)
                remaining -= len(block)
            if source.read(1):
                return {**result, "reason": "local_file_changed"}
            after = os.fstat(source.fileno())
            current = path.lstat()
            if (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns) != (
                    opened.st_dev, opened.st_ino, opened.st_size, opened.st_mtime_ns) or (
                    current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns) != (
                    after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns):
                return {**result, "reason": "local_file_changed"}
        actual = "sha256:" + hasher.hexdigest()
    except FileNotFoundError:
        return {**result, "reason": "missing_or_unsafe_local_file"}
    except (OSError, ValueError):
        return {**result, "reason": "local_read_error"}
    return {**result, "status": "pass" if actual == digest.lower() else "fail",
            "reason": "digest_matches" if actual == digest.lower() else "digest_mismatch",
            "expected_digest": digest.lower(), "actual_digest": actual}


POLICY_KEYS = {"strict", "expected_tag", "required_assets", "required_workflows",
               "required_checks", "require_release_head", "require_immutable_release",
               "phase", "branch", "expected_head"}


def load_json_file(path: Path, label: str = "JSON file", *, max_bytes: int = 65536) -> object:
    def unique(pairs):
        value = {}
        for key, data in pairs:
            if key in value:
                raise ValueError(f"{label} contains a duplicate key.")
            value[key] = data
        return value
    try:
        with path.open("rb") as file:
            raw = file.read(max_bytes + 1)
        if len(raw) > max_bytes:
            raise ValueError(f"{label} exceeds the {max_bytes // 1024} KiB size limit.")
        return json.loads(raw, object_pairs_hook=unique)
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError):
        raise ValueError(f"Cannot read or parse {label}.") from None


def validate_policy(policy: object) -> dict:
    if not isinstance(policy, dict) or set(policy) - POLICY_KEYS:
        raise ValueError("Policy must be a JSON object with supported keys only.")
    for key in ("strict", "require_release_head", "require_immutable_release"):
        if key in policy and not isinstance(policy[key], bool):
            raise ValueError(f"Policy {key} must be boolean.")
    if "expected_tag" in policy and (not isinstance(policy["expected_tag"], str) or
                                     not policy["expected_tag"].strip() or len(policy["expected_tag"]) > 1024):
        raise ValueError("Policy expected_tag must be a non-empty string (max 1024 characters).")
    for key in ("required_assets", "required_workflows", "required_checks"):
        if key in policy and (not isinstance(policy[key], list) or len(policy[key]) > 50 or
                              any(not isinstance(v, str) or not v.strip() or len(v) > 1024
                                  for v in policy[key])):
            raise ValueError(f"Policy {key} must contain at most 50 non-empty strings of up to 1024 characters.")
    if policy.get("phase", "published") not in ("candidate", "published"):
        raise ValueError("phase must be candidate or published.")
    if "branch" in policy:
        validate_branch(policy["branch"])
    if "expected_head" in policy:
        validate_sha(policy["expected_head"])
    validate_phase(policy.get("phase", "published"), any(policy.get(k) for k in (
        "expected_tag", "required_assets", "require_release_head", "require_immutable_release")))
    return policy


def load_policy(path: Path) -> dict:
    return validate_policy(load_json_file(path, "policy JSON"))


def validate_repository(repo: object) -> str:
    if not isinstance(repo, str) or len(repo) > 200 or not REPO_RE.fullmatch(repo) or any(
            p in {".", ".."} for p in repo.split("/")):
        raise ValueError("Expected a GitHub repository in OWNER/REPO format.")
    return repo


def validate_branch(branch: object) -> str:
    if (not isinstance(branch, str) or not 1 <= len(branch) <= 255 or
            branch.startswith("-") or branch.endswith(".") or ".." in branch or
            "@{" in branch or any(c.isspace() or not c.isprintable() or c in "~^:?*[]\\" for c in branch) or
            any(not part or part.startswith(".") or part.endswith(".lock") for part in branch.split("/")) or
            branch == "@"):
        raise ValueError("Invalid branch name.")
    return branch


def validate_sha(sha: object) -> str:
    if not isinstance(sha, str) or not SHA_RE.fullmatch(sha):
        raise ValueError("Expected a full 40-character commit SHA.")
    return sha.lower()


def validate_phase(phase: str, release_only: bool) -> None:
    if phase not in ("candidate", "published"):
        raise ValueError("phase must be candidate or published.")
    if phase == "candidate" and release_only:
        raise ValueError("Candidate mode cannot use published-release requirements.")


def branch_head(api: GitHub, base: str, branch: str) -> str:
    """Resolve the full heads ref, never a potentially ambiguous branch or tag name."""
    branch = validate_branch(branch)
    ref = api.get(base + "/git/ref/heads/" + quote(branch, safe="/"))
    obj = ref.get("object", {})
    sha = obj.get("sha")
    if ref.get("ref") != "refs/heads/" + branch or obj.get("type") != "commit" or not isinstance(
            sha, str) or not SHA_RE.fullmatch(sha):
        raise ApiError("GitHub did not return the expected branch commit reference.")
    return sha.lower()


def current_workflows(api: GitHub, repo: str, branch: str, head: str):
    base = "/repos/" + repo
    runs_data = api.get(base + "/actions/runs", branch=branch, event="push",
                        head_sha=head, per_page=100)
    runs = runs_data["workflow_runs"]
    latest = {}
    for run in runs:
        # Never mistake stale or scheduled checks for the current commit's CI.
        if (run.get("head_sha") != head or run.get("event") != "push" or
                run.get("head_branch", branch) != branch):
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
        "url": f"https://github.com/{repo}/actions/runs/{run['id']}"
               if isinstance(run["id"], int) and run["id"] > 0 else None,
    } for run in sorted(latest.values(), key=lambda r: r["id"])]
    return latest, evidence_runs, runs_data.get("total_count", len(runs)) > len(runs)


def inspect(repo: str, api: GitHub, *, expected_tag: str | None = None,
            required_assets: tuple[str, ...] = (), required_workflows: tuple[str, ...] = (),
            required_checks: tuple[str, ...] = (), require_release_head: bool = False,
            verify_local_assets: Path | None = None, require_immutable_release: bool = False,
            phase: str = "published", branch: str | None = None, expected_head: str | None = None) -> dict:
    repo = validate_repository(repo)
    base = "/repos/" + repo
    validate_phase(phase, bool(expected_tag is not None or required_assets or require_release_head
                               or verify_local_assets is not None or require_immutable_release))
    if expected_head is not None:
        expected_head = validate_sha(expected_head)
    branch = validate_branch(branch) if branch is not None else api.get(base).get("default_branch")
    if not isinstance(branch, str) or not branch:
        raise ApiError("Repository default branch could not be determined.")
    try:
        head = branch_head(api, base, branch)
    except ApiError as exc:
        if exc.status in (404, 409):
            raise ApiError("Selected branch is empty or unavailable.", exc.status) from None
        raise
    if expected_head is not None and expected_head != head:
        raise ApiError("Selected branch does not match the expected commit SHA.")
    checks: list[Check] = []

    latest, evidence_runs, partial = current_workflows(api, repo, branch, head)
    blockers = [r for r in evidence_runs if r["status"] != "completed" or
                r["conclusion"] not in {"success", "skipped", "neutral"}]
    successes = sum(r["status"] == "completed" and r["conclusion"] == "success"
                    for r in evidence_runs)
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
    if phase == "candidate" and ci_status == "warn":
        ci_status = "fail"
    checks.append(Check("current_ci", ci_status, ci_summary,
                        "Review required checks and failed or missing workflows." if ci_status != "pass"
                        else "Confirm repository-specific release gates before publishing.",
                        {"head_sha": head, "runs": evidence_runs, "partial": partial}))

    if required_workflows:
        missing = []
        for name in required_workflows:
            matches = [r for r in latest.values() if r.get("name") == name]
            if not matches or any(r.get("status") != "completed" or r.get("conclusion") != "success"
                                  for r in matches):
                missing.append(name)
        failed = bool(missing) or partial
        checks.append(Check("required_workflows", "fail" if failed else "pass",
                            "Required workflows are missing, unsuccessful, or incompletely observed." if failed else
                            "Required workflows succeeded on the current commit.",
                            "Run or repair the missing required workflows before releasing.",
                            {"required": [clean(name) for name in required_workflows],
                             "not_successful": [clean(name) for name in missing], "partial": partial,
                             "url": f"https://github.com/{repo}/commit/{head}/checks"}))

    if required_checks:
        check_data = api.get(base + "/commits/" + head + "/check-runs", filter="latest", per_page=100)
        observed = [r for r in check_data["check_runs"] if r.get("head_sha") == head]
        unsuccessful = []
        for name in required_checks:
            if ":" in name:
                app, check_name = name.split(":", 1)
                matches = [r for r in observed if (r.get("app") or {}).get("slug") == app
                           and r.get("name") == check_name]
            else:
                matches = [r for r in observed if r.get("name") == name]
            if not matches or any(r.get("status") != "completed" or
                                  r.get("conclusion") != "success" for r in matches):
                unsuccessful.append(name)
        partial_checks = check_data.get("total_count", len(observed)) > len(check_data["check_runs"])
        status = "fail" if unsuccessful or partial_checks else "pass"
        checks.append(Check("required_check_runs", status,
                            "Required check runs are missing or unsuccessful." if unsuccessful else
                            "Required check-run evidence is incomplete." if partial_checks else
                            "Required individual check runs succeeded on the current commit.",
                            "Inspect the required job or external integration and confirm branch protection.",
                            {"required": [clean(name) for name in required_checks],
                             "not_successful": [clean(name) for name in unsuccessful],
                             "partial": partial_checks, "url": f"https://github.com/{repo}/commit/{head}/checks"}))

    if phase == "published":
        try:
            release = api.get(base + "/releases/latest")
        except ApiError as exc:
            if exc.status != 404:
                raise
            release = None
        uploaded = []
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
                                 "published_at": release.get("published_at"),
                                 "immutable": release.get("immutable"),
                                 "url": f"https://github.com/{repo}/releases/tag/{quote(release.get('tag_name', ''), safe='')}"}))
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

        if expected_tag is not None:
            actual_tag = None if release is None else release.get("tag_name")
            matches = expected_tag == actual_tag
            checks.append(Check("expected_tag", "pass" if matches else "fail",
                                "Latest stable release matches the expected tag." if matches else
                                "Latest stable release does not match the expected tag.",
                                "Check that the intended version has been published.",
                                {"expected": clean(expected_tag),
                                 "observed": clean(actual_tag) if actual_tag is not None else None}))
        if required_assets:
            uploaded_names = [str(a.get("name", "")) for a in uploaded]
            missing_assets = [pattern for pattern in required_assets
                              if not any(fnmatch.fnmatchcase(name, pattern) for name in uploaded_names)]
            checks.append(Check("required_assets", "fail" if missing_assets else "pass",
                                "Required asset patterns did not match uploaded files." if missing_assets else
                                "Every required asset pattern matched a non-empty uploaded file.",
                                "Verify platform-specific build and upload steps for missing assets.",
                                {"required_patterns": [clean(pattern) for pattern in required_assets],
                                 "missing_patterns": [clean(pattern) for pattern in missing_assets]}))

        if require_release_head:
            actual = None
            if release is not None and release.get("tag_name"):
                try:
                    actual = resolve_tag_commit(api, base, release["tag_name"])
                except ApiError as exc:
                    if exc.status != 404:
                        raise
            matches = actual == head
            checks.append(Check("release_head", "pass" if matches else "fail",
                                "The latest release tag resolves to the inspected commit." if matches else
                                "The latest release tag does not resolve to the inspected commit.",
                                "Investigate the tag and release commit before distributing assets.",
                                {"release_commit_sha": actual, "head_sha": head}))
        if require_immutable_release:
            immutable = release is not None and release.get("immutable") is True
            checks.append(Check("immutable_release", "pass" if immutable else "fail",
                                "GitHub reports the latest release as immutable." if immutable else
                                "GitHub does not report an immutable latest release.",
                                "Review immutable release settings and validate the release attestation with GitHub CLI.",
                                {"immutable": release.get("immutable") if release is not None else None,
                                 "attestation_verified": False}))
        if verify_local_assets is not None:
            results = [verify_local_asset(a, verify_local_assets) for a in uploaded]
            failed = not results or any(r["status"] != "pass" for r in results)
            checks.append(Check("local_asset_integrity", "fail" if failed else "pass",
                                "One or more local release assets could not be verified." if failed else
                                "Local asset sizes and SHA-256 digests match GitHub release metadata.",
                                "Obtain the expected files from a trusted source and verify their provenance.",
                                {"assets": results, "digest_source": "GitHub release asset metadata"}))

    pulls = api.get(base + "/pulls", state="open", per_page=100)
    checks.append(Check("open_pull_requests", "info", f"{len(pulls)}"
                        + ("+" if len(pulls) == 100 else "") + " open pull request(s) observed.",
                        "Review relevant PRs; open PRs alone are not release blockers.",
                        {"observed_count": len(pulls), "may_be_truncated": len(pulls) == 100,
                         "numbers": [p["number"] for p in pulls]}))

    final_head = branch_head(api, base, branch)
    consistent = final_head == head
    checks.append(Check("head_consistency", "pass" if consistent else "fail",
                        "Selected branch commit remained unchanged during inspection." if consistent else
                        "Selected branch advanced during the inspection; results are stale.",
                        "Run a fresh inspection against the new head before taking action.",
                        {"initial_sha": head, "observed_final_sha": final_head,
                         "url": f"https://github.com/{repo}/commit/{final_head}"}))
    counts = {s: sum(check.status == s for check in checks) for s in ("pass", "fail", "warn", "info")}
    return {"schema_version": "1", "tool_version": VERSION, "repository": repo,
            "branch": branch, "head_sha": head, "phase": phase, "counts": counts,
            "policy": {"expected_tag": expected_tag, "required_assets": sorted(set(required_assets)),
                       "required_workflows": sorted(set(required_workflows)),
                       "required_checks": sorted(set(required_checks)), "require_release_head": require_release_head,
                       "require_immutable_release": require_immutable_release,
                       "local_asset_verification": verify_local_assets is not None},
            "checks": [asdict(c) for c in checks],
            "result": "fail" if counts["fail"] else "warn" if counts["warn"] else "pass"}


def print_report(report: dict) -> None:
    print(f'{report["repository"]} @ {report["branch"]} ({report["head_sha"][:12]}) · {report.get("phase", "published")}')
    print(" | ".join(f"{name.upper()} {report['counts'][name]}" for name in ("fail", "warn", "pass", "info")))
    for check in sorted(report["checks"], key=lambda c: {"fail": 0, "warn": 1, "info": 2, "pass": 3}[c["status"]]):
        print(f'[{check["status"].upper():4}] {check["id"]}: {check["summary"]}')
        print(f'       Next: {check["next_action"]}')
        if check["id"] == "latest_release" and check["evidence"].get("tag"):
            print("       Tag: " + check["evidence"]["tag"])
        if check["id"] == "current_ci":
            for run in check["evidence"]["runs"]:
                print(f'       #{run["id"]} {run["name"]}: '
                      f'{clean(run["conclusion"] or run["status"])}')
    print("Result: " + report["result"].upper())


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repository", help="GitHub repository, OWNER/REPO")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON only.")
    parser.add_argument("--strict", action="store_true", help="Treat warnings as exit code 1.")
    parser.add_argument("--version", action="version", version=VERSION)
    parser.add_argument("--phase", choices=("candidate", "published"), help="Candidate checks CI before publication; published checks release metadata.")
    parser.add_argument("--branch", help="Inspect an exact branch instead of the default branch.")
    parser.add_argument("--expected-head", help="Require an exact 40-character branch commit SHA.")
    parser.add_argument("--expected-tag", help="Require the latest stable release to match this tag.")
    parser.add_argument("--require-asset", action="append", default=[], metavar="GLOB",
                        help="Require an uploaded non-empty asset matching this case-sensitive glob. Repeatable.")
    parser.add_argument("--require-workflow", action="append", default=[], metavar="NAME",
                        help="Require a successful current-commit push workflow by exact name. Repeatable.")
    parser.add_argument("--require-check", action="append", default=[], metavar="NAME",
                        help="Require an individual check run, by name or app-slug:name. Repeatable.")
    parser.add_argument("--require-release-head", action="store_true",
                        help="Require the latest release tag to resolve to the exact inspected commit.")
    parser.add_argument("--require-immutable-release", action="store_true",
                        help="Require GitHub to report the latest release as immutable.")
    parser.add_argument("--verify-local-assets", type=Path, metavar="DIR",
                        help="Verify local copies against GitHub asset SHA-256 metadata; never downloads.")
    parser.add_argument("--policy", type=Path, metavar="FILE",
                        help="Read a local JSON policy; CLI list options add requirements.")
    args = parser.parse_args(argv)
    try:
        api = GitHub(os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN"))
        policy = load_policy(args.policy) if args.policy else {}
        args.strict = args.strict or policy.get("strict", False)
        args.expected_tag = args.expected_tag if args.expected_tag is not None else policy.get("expected_tag")
        args.require_asset = list(dict.fromkeys(policy.get("required_assets", []) + args.require_asset))
        args.require_workflow = list(dict.fromkeys(policy.get("required_workflows", []) + args.require_workflow))
        args.require_check = list(dict.fromkeys(policy.get("required_checks", []) + args.require_check))
        args.require_release_head = args.require_release_head or policy.get("require_release_head", False)
        args.require_immutable_release = (args.require_immutable_release or
                                          policy.get("require_immutable_release", False))
        if args.verify_local_assets is not None:
            try:
                args.verify_local_assets = args.verify_local_assets.resolve(strict=True)
                if not args.verify_local_assets.is_dir():
                    raise ValueError("Local asset verification requires a directory.")
            except (OSError, RuntimeError):
                raise ValueError("Local asset directory is unavailable.") from None
        if any(not item.strip() for item in args.require_asset + args.require_workflow + args.require_check):
            raise ValueError("Required asset patterns and check/workflow names must not be empty.")
        if args.expected_tag is not None and not args.expected_tag.strip():
            raise ValueError("Expected tag must not be empty.")
        report = inspect(args.repository, api, expected_tag=args.expected_tag,
                         required_assets=tuple(args.require_asset),
                         required_workflows=tuple(args.require_workflow), required_checks=tuple(args.require_check),
                         require_release_head=args.require_release_head,
                         verify_local_assets=args.verify_local_assets,
                         require_immutable_release=args.require_immutable_release,
                         phase=args.phase or policy.get("phase", "published"),
                         branch=args.branch if args.branch is not None else policy.get("branch"),
                         expected_head=args.expected_head if args.expected_head is not None else policy.get("expected_head"))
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
