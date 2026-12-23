import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import gh_release_batch as b
import gh_release_preflight as p
from tests.test_preflight import FakeAPI, run


class RepositoryAPI(FakeAPI):
    def get(self, path, **params):
        if "/example/inaccessible" in path:
            raise p.ApiError("Access denied.", 403)
        if path.endswith("/actions/runs") and "/example/failing/" in path:
            return {"total_count": 1, "workflow_runs": [run(conclusion="failure")]}
        if path.endswith("/releases/latest") and "/example/warning/" in path:
            raise p.ApiError("Not found", 404)
        return super().get(path, **params)


def entry(repo, policy=None):
    return {"repository": repo, "policy": policy if policy is not None else {}}


class BatchTests(unittest.TestCase):
    def batch(self, entries, **kwargs):
        return b.inspect_many(entries, make_api=RepositoryAPI, **kwargs)

    def test_mixed_results_preserved(self):
        entries = [entry("example/failing"), entry("example/healthy"),
                   entry("example/inaccessible"), entry("example/warning")]
        report = self.batch(entries, jobs=4)
        self.assertEqual([r["repository"] for r in report["repositories"]],
                         [r["repository"] for r in entries])
        self.assertEqual(report["counts"], {"pass": 1, "warn": 1, "fail": 1, "error": 1})
        self.assertEqual(report["result"], "error")
        self.assertEqual(report["exit_code"], 2)

    def test_compact_is_default(self):
        report = self.batch([entry("example/failing")])
        item = report["repositories"][0]
        self.assertNotIn("report", item)
        self.assertEqual(item["findings"][0]["id"], "current_ci")
        self.assertNotIn("evidence", item["findings"][0])

    def test_full_report(self):
        report = self.batch([entry("example/healthy")], full=True)
        self.assertEqual(report["detail"], "full")
        self.assertEqual(report["repositories"][0]["report"]["result"], "pass")

    def test_strict_flags(self):
        self.assertEqual(self.batch([entry("example/warning")])["exit_code"], 0)
        self.assertEqual(self.batch([entry("example/warning")], strict=True)["exit_code"], 1)
        self.assertEqual(self.batch([entry("example/warning", {"strict": True})])["exit_code"], 1)

    def test_per_repository_policy(self):
        report = self.batch([entry("example/one", {"expected_tag": "v1.0.0"}),
                             entry("example/two", {"expected_tag": "v2.0.0"})])
        self.assertEqual([item["result"] for item in report["repositories"]], ["pass", "fail"])

    def test_invalid_manifest_rejected_before_network(self):
        cases = [[], [entry("example/one"), entry("EXAMPLE/ONE")],
                 [entry("example/a", {"strict": "true"})],
                 [entry("https://other.example/a")], [entry("example/a")] * 21,
                 [{"repository": "example/a", "token": "secret"}]]
        for entries in cases:
            with self.subTest(entries=entries), self.assertRaises(ValueError):
                b.inspect_many(entries, make_api=lambda: self.fail("Unexpected network"))

    def test_jobs_bounds(self):
        for workers in (0, 5, True):
            with self.subTest(workers=workers), self.assertRaises(ValueError):
                self.batch([entry("example/one")], jobs=workers)

    def test_manifest_cli(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "manifest.json"
            path.write_text(json.dumps({"repositories": [entry("example/healthy")]}))
            stdout = io.StringIO()
            report = self.batch([entry("example/healthy")])
            with patch.object(b, "inspect_many", return_value=report) as mocked, contextlib.redirect_stdout(stdout):
                code = b.main(["--manifest", str(path), "--json"])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(stdout.getvalue())["result"], "pass")
            self.assertEqual(mocked.call_args.args[0], [entry("example/healthy")])

    def test_conflicting_input_modes(self):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            code = b.main(["example/one", "--manifest", "anything.json", "--json"])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(stdout.getvalue())["result"], "error")


if __name__ == "__main__":
    unittest.main()
