"""Fail-closed validation of a reviewed release request and the same-run CI artifact."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import stat
import subprocess
import uuid

VERSION = re.compile(r"(?:0|[1-9][0-9]{0,8})\.(?:0|[1-9][0-9]{0,8})\.(?:0|[1-9][0-9]{0,8})\Z")
SHA = re.compile(r"[a-f0-9]{40}\Z")
DIGEST = re.compile(r"[a-f0-9]{64}\Z")
CONTROL_FILES = frozenset((".github/release-request.json", ".github/workflows/ci.yml",
                           "tools/verify_release_request.py", "tools/check_package.py", "tests/test_release_request.py",
                           "RELEASING.md"))
MAX_ARTIFACT_BYTES = 16 * 1024 * 1024


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key.")
        result[key] = value
    return result


def bounded_read(path: Path, limit: int) -> bytes:
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_size <= 0 or st.st_size > limit:
        raise ValueError("Artifact or request is not a bounded regular file.")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) != st.st_size or len(data) > limit:
        raise ValueError("File length changed or exceeded limit.")
    return data


def load_request(path: Path) -> dict:
    request = json.loads(bounded_read(path, 4096), object_pairs_hook=unique)
    if not isinstance(request, dict) or set(request) != {"version", "source_commit", "wheel_sha256"}:
        raise ValueError("Unexpected release request fields.")
    for key, pattern in (("version", VERSION), ("source_commit", SHA), ("wheel_sha256", DIGEST)):
        if not isinstance(request[key], str) or not pattern.fullmatch(request[key]):
            raise ValueError(f"Invalid release request {key}.")
    return request


def validate_changes(changed: list[str]) -> None:
    if set(changed) - CONTROL_FILES:
        raise ValueError("Source changed after approval; obtain a new reviewed release request.")


def verify_commit(request: dict, head: str) -> None:
    if not SHA.fullmatch(head):
        raise ValueError("Expected a full lowercase commit SHA.")
    if subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip() != head:
        raise ValueError("The checked-out commit does not match the triggering commit.")
    source = request["source_commit"]
    subprocess.run(["git", "merge-base", "--is-ancestor", source, head], check=True)
    changed = subprocess.check_output(["git", "diff", "--name-only", "--no-renames",
                                       "-z", source, head, "--"])
    validate_changes([name.decode("utf-8") for name in changed.split(b"\0") if name])


def verify_artifact(request: dict, directory: Path) -> dict[str, str]:
    version = request["version"]
    wheel = f"gh_release_preflight-{version}-py3-none-any.whl"
    expected = {wheel, "SHA256SUMS.txt", "sbom.cdx.json"}
    if directory.is_symlink() or {p.name for p in directory.iterdir()} != expected:
        raise ValueError("Unexpected files in the CI package artifact.")
    digests = {name: hashlib.sha256(bounded_read(directory / name, MAX_ARTIFACT_BYTES)).hexdigest()
               for name in expected}
    if digests[wheel] != request["wheel_sha256"]:
        raise ValueError("Wheel differs from the approved SHA-256 digest.")
    manifest = bounded_read(directory / "SHA256SUMS.txt", 4096).decode("ascii")
    expected_manifest = f"{digests[wheel]}  {wheel}\n{digests['sbom.cdx.json']}  sbom.cdx.json\n"
    if manifest != expected_manifest:
        raise ValueError("Checksum manifest does not exactly describe the approved wheel and SBOM.")
    bom = json.loads(bounded_read(directory / "sbom.cdx.json", 65536), object_pairs_hook=unique)
    component = bom["metadata"]["component"]
    expected_serial = f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, f'pkg:pypi/gh-release-preflight@{version}#sha256={digests[wheel]}')}"
    if (bom.get("$schema") != "https://cyclonedx.org/schema/bom-1.6.schema.json"
            or bom.get("serialNumber") != expected_serial
            or bom["bomFormat"] != "CycloneDX" or bom["specVersion"] != "1.6"
            or component["name"] != "gh-release-preflight" or component["version"] != version
            or {"alg": "SHA-256", "content": digests[wheel]} not in component["hashes"]
            or bom["components"] != []):
        raise ValueError("SBOM is inconsistent with the reviewed core distribution.")
    return {"approved": "true", "version": version, "wheel": wheel, "wheel_sha256": digests[wheel],
            "sbom_sha256": digests["sbom.cdx.json"], "manifest_sha256": digests["SHA256SUMS.txt"]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", type=Path, default=Path(".github/release-request.json"))
    parser.add_argument("--head")
    parser.add_argument("--dist", type=Path)
    parser.add_argument("--request-only", action="store_true")
    parser.add_argument("--github-output", type=Path)
    args = parser.parse_args()
    try:
        request = load_request(args.request)
        if args.request_only:
            print(request["version"])
            return 0
        if not args.head or args.dist is None or args.github_output is None:
            raise ValueError("Supply --head, --dist and --github-output.")
        verify_commit(request, args.head)
        values = verify_artifact(request, args.dist)
        with args.github_output.open("a", encoding="utf-8") as output:
            for key, value in values.items():
                output.write(f"{key}={value}\n")
        print("Approved exact-source artifact verified.")
        return 0
    except (ValueError, OSError, KeyError, TypeError, AttributeError, subprocess.CalledProcessError):
        print("Release request or CI artifact verification failed; publication is blocked.")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
