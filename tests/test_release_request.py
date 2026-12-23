"""Offline tests of the release-request security gate."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import uuid
from unittest.mock import patch

from tools.check_package import sbom as generate_sbom
from tools.verify_release_request import load_request, validate_changes, verify_artifact, verify_commit

WHEEL = "gh_release_preflight-0.3.0-py3-none-any.whl"
HEAD = "a" * 40


class ReleaseRequestTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.dist = self.root / "dist"
        self.dist.mkdir()
        self.request = {"version": "0.3.0", "source_commit": HEAD,
                        "wheel_sha256": hashlib.sha256(b"wheel fixture").hexdigest()}
        (self.dist / WHEEL).write_bytes(b"wheel fixture")
        sbom = generate_sbom("gh-release-preflight", "0.3.0", self.request["wheel_sha256"])
        (self.dist / "sbom.cdx.json").write_text(json.dumps(sbom), encoding="utf-8")
        self.write_checksums()

    def write_checksums(self):
        manifest = "".join(f"{hashlib.sha256((self.dist / name).read_bytes()).hexdigest()}  {name}\n"
                           for name in (WHEEL, "sbom.cdx.json"))
        (self.dist / "SHA256SUMS.txt").write_bytes(manifest.encode("ascii"))

    def test_request_exact_fields_and_patterns(self):
        file = self.root / "request.json"
        file.write_text(json.dumps(self.request), encoding="utf-8")
        self.assertEqual(load_request(file), self.request)
        for changes in ({"version": "../bad"}, {"version": "01.2.3"}, {"source_commit": "main"},
                        {"wheel_sha256": "bad"}, {"unexpected": "true"}):
            file.write_text(json.dumps({**self.request, **changes}), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_request(file)
        file.write_text('{"version":"0.3.0","version":"0.3.1"}', encoding="utf-8")
        with self.assertRaises(ValueError):
            load_request(file)

    def test_artifact_pinned_content(self):
        result = verify_artifact(self.request, self.dist)
        self.assertEqual(result["approved"], "true")
        self.assertEqual(result["wheel_sha256"], self.request["wheel_sha256"])
        (self.dist / WHEEL).write_bytes(b"changed")
        self.write_checksums()
        with self.assertRaises(ValueError):
            verify_artifact(self.request, self.dist)

    def test_cyclonedx_detection_and_deterministic_serial(self):
        digest = self.request["wheel_sha256"]
        first = generate_sbom("gh-release-preflight", "0.3.0", digest)
        self.assertEqual(first, generate_sbom("gh-release-preflight", "0.3.0", digest))
        self.assertEqual(first["$schema"], "https://cyclonedx.org/schema/bom-1.6.schema.json")
        self.assertEqual(first["bomFormat"], "CycloneDX")
        self.assertEqual(first["specVersion"], "1.6")
        self.assertTrue(first["serialNumber"].startswith("urn:uuid:"))
        self.assertEqual(uuid.UUID(first["serialNumber"][9:]).version, 5)
        self.assertNotEqual(first["serialNumber"], generate_sbom("gh-release-preflight", "0.3.0", "b"*64)["serialNumber"])
        # The exact current pinned actions/attest detector requires all three fields.
        self.assertTrue(all(first.get(field) for field in ("bomFormat", "serialNumber", "specVersion")))
        del first["serialNumber"]
        (self.dist / "sbom.cdx.json").write_text(json.dumps(first), encoding="utf-8")
        self.write_checksums()
        with self.assertRaises(ValueError):
            verify_artifact(self.request, self.dist)

    def test_malformed_manifest_and_sbom(self):
        path = self.dist / "SHA256SUMS.txt"
        path.write_text("0  ../../outside\n", encoding="utf-8")
        with self.assertRaises(ValueError):
            verify_artifact(self.request, self.dist)
        (self.dist / "sbom.cdx.json").write_text('{"bomFormat":"different"}', encoding="utf-8")
        self.write_checksums()
        with self.assertRaises((ValueError, KeyError)):
            verify_artifact(self.request, self.dist)

    def test_unexpected_files_and_symlinks(self):
        extra = self.dist / "extra"
        extra.write_bytes(b"x")
        with self.assertRaises(ValueError):
            verify_artifact(self.request, self.dist)
        extra.unlink()
        path = self.dist / WHEEL
        path.unlink()
        outside = self.root / "outside"
        outside.write_bytes(b"wheel fixture")
        try:
            path.symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("Symlink creation unavailable")
        with self.assertRaises(ValueError):
            verify_artifact(self.request, self.dist)

    def test_changed_source_is_blocked(self):
        validate_changes([".github/release-request.json", ".github/workflows/ci.yml"])
        with self.assertRaises(ValueError):
            validate_changes(["gh_release_preflight.py"])
        with patch("tools.verify_release_request.subprocess.check_output",
                   side_effect=[HEAD + "\n", b".github/release-request.json\x00"]), patch("tools.verify_release_request.subprocess.run"):
            verify_commit(self.request, HEAD)
        with patch("tools.verify_release_request.subprocess.check_output", return_value="b" * 40 + "\n"):
            with self.assertRaises(ValueError):
                verify_commit(self.request, HEAD)


if __name__ == "__main__":
    unittest.main()
