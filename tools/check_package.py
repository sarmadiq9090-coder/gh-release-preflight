"""Build twice from clean sources, inspect and install the wheel, and produce an SBOM."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
import venv
import zipfile
from email.parser import BytesParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULES = ("gh_release_preflight", "gh_release_batch", "gh_release_mcp",
           "gh_release_watch", "gh_release_compare", "gh_release_report")
BUILD_FILES = ("pyproject.toml", "README.md", "LICENSE", *(m + ".py" for m in MODULES))


def build(work: Path, env: dict) -> Path:
    source, wheels = work / "source", work / "wheels"
    source.mkdir(parents=True)
    wheels.mkdir()
    for name in BUILD_FILES:
        shutil.copyfile(ROOT / name, source / name)
    subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-index", "--no-deps",
                    "--no-build-isolation", "--no-cache-dir", "--wheel-dir", str(wheels), str(source)],
                   check=True, timeout=120, cwd=work, env=env)
    wheel, = wheels.glob("*.whl")
    return wheel


def sbom(name: str, version: str, digest: str) -> dict:
    ref = f"pkg:pypi/{name}@{version}"
    # Stable UUID for the same package bytes, required by GitHub's CycloneDX detector.
    serial = uuid.uuid5(uuid.NAMESPACE_URL, f"{ref}#sha256={digest}")
    return {"$schema": "https://cyclonedx.org/schema/bom-1.6.schema.json",
            "bomFormat": "CycloneDX", "specVersion": "1.6", "serialNumber": f"urn:uuid:{serial}", "version": 1,
            "metadata": {"component": {"type": "library", "name": name, "version": version,
                                       "bom-ref": ref, "purl": ref,
                                       "hashes": [{"alg": "SHA-256", "content": digest}]},
                         "properties": [{"name": "gh-release-preflight:scope",
                                         "value": "Core wheel only; optional MCP dependencies excluded."}]},
            "components": [], "dependencies": [{"ref": ref, "dependsOn": []}]}


def main() -> int:
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    # A fixed ZIP timestamp plus a pinned toolchain reproduces the wheel across clean builds.
    env = dict(os.environ, SOURCE_DATE_EPOCH=os.environ.get("SOURCE_DATE_EPOCH", "1704067200"),
               PYTHONHASHSEED="0", PYTHONPATH="")
    with tempfile.TemporaryDirectory(prefix="gh-preflight-build-") as temp:
        work = Path(temp)
        wheel = build(work / "first", env)
        second = build(work / "second", env)
        assert wheel.name == second.name and wheel.read_bytes() == second.read_bytes(), "Wheel is not reproducible."
        with zipfile.ZipFile(wheel) as archive:
            names = archive.namelist()
            assert all(module + ".py" in names for module in MODULES)
            assert not any(n.startswith(("tests/", "tools/")) for n in names)
            assert any(n.endswith(".dist-info/licenses/LICENSE") for n in names)
            assert any(n.endswith(".dist-info/RECORD") for n in names)
            metadata_name, = (n for n in names if n.endswith(".dist-info/METADATA"))
            metadata = BytesParser().parsebytes(archive.read(metadata_name))
            assert all("extra ==" in req for req in metadata.get_all("Requires-Dist", [])), "Unexpected core dependency."
        environment = work / "venv"
        venv.EnvBuilder(with_pip=True).create(environment)
        bin_dir = environment / ("Scripts" if os.name == "nt" else "bin")
        suffix = ".exe" if os.name == "nt" else ""
        python = bin_dir / ("python" + suffix)
        subprocess.run([str(python), "-m", "pip", "install", "--no-index", "--no-deps", str(wheel)],
                       check=True, timeout=120, cwd=work)
        for name in ("gh-release-preflight", "gh-release-batch", "gh-release-watch",
                     "gh-release-compare", "gh-release-report"):
            result = subprocess.run([str(bin_dir / (name + suffix)), "--version"], text=True,
                                    capture_output=True, check=True, timeout=15, cwd=work, env=env)
            assert result.stdout.strip() == metadata["Version"], result.stdout
        missing = subprocess.run([str(bin_dir / ("gh-release-mcp" + suffix))], text=True,
                                 capture_output=True, stdin=subprocess.DEVNULL, timeout=15, cwd=work, env=env)
        assert missing.returncode == 2 and "MCP SDK is missing" in missing.stderr
        target = dist / wheel.name
        target.write_bytes(wheel.read_bytes())
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        bom = dist / "sbom.cdx.json"
        bom.write_text(json.dumps(sbom(metadata["Name"], metadata["Version"], digest), indent=2) + "\n", encoding="utf-8")
        sums = "".join(f"{hashlib.sha256(file.read_bytes()).hexdigest()}  {file.name}\n" for file in (target, bom))
        (dist / "SHA256SUMS.txt").write_text(sums, encoding="utf-8")
        print(f"Two independent, byte-identical wheels built and installed: {target.name}")
        print(f"SHA-256: {digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
