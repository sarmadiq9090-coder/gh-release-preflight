"""Build and smoke-test one local wheel in an isolated environment without PyPI access."""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import tempfile
import venv
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="gh-preflight-build-") as temp:
        work = Path(temp)
        wheels = work / "wheels"
        wheels.mkdir()
        subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-index", "--no-deps",
                        "--no-build-isolation", "--wheel-dir", str(wheels), str(ROOT)],
                       check=True, timeout=120, cwd=work)
        wheel, = wheels.glob("*.whl")
        with zipfile.ZipFile(wheel) as archive:
            names = archive.namelist()
            assert "gh_release_preflight.py" in names
            assert "gh_release_batch.py" in names
            assert "gh_release_mcp.py" in names
            assert not any(n.startswith(("tests/", "tools/")) for n in names)
            assert any(n.endswith(".dist-info/licenses/LICENSE") for n in names)
            assert any(n.endswith(".dist-info/RECORD") for n in names)
        environment = work / "venv"
        venv.EnvBuilder(with_pip=True).create(environment)
        bin_dir = environment / ("Scripts" if os.name == "nt" else "bin")
        suffix = ".exe" if os.name == "nt" else ""
        python = bin_dir / ("python" + suffix)
        subprocess.run([str(python), "-m", "pip", "install", "--no-index", "--no-deps", str(wheel)],
                       check=True, timeout=120, cwd=work)
        import_env = dict(os.environ, PYTHONPATH="")
        for name in ("gh-release-preflight", "gh-release-batch"):
            result = subprocess.run([str(bin_dir / (name + suffix)), "--version"], text=True,
                                    capture_output=True, check=True, timeout=15, cwd=work, env=import_env)
            assert result.stdout.strip() == "0.3.0", result.stdout
        missing = subprocess.run([str(bin_dir / ("gh-release-mcp" + suffix))], text=True,
                                 capture_output=True, stdin=subprocess.DEVNULL, timeout=15, cwd=work,
                                 env=import_env)
        assert missing.returncode == 2 and "MCP SDK is missing" in missing.stderr
        target = dist / wheel.name
        target.write_bytes(wheel.read_bytes())
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        (dist / "SHA256SUMS.txt").write_text(f"{digest}  {target.name}\n", encoding="utf-8")
        print(f"Wheel built and installed in an isolated venv: {target.name}")
        print(f"SHA-256: {digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
