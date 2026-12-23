import contextlib
import hashlib
import importlib.util
import copy
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock
from urllib.error import HTTPError

import gh_release_preflight as p
import gh_release_batch as b
import gh_release_compare as c
import gh_release_watch as w
import gh_release_report as h
import gh_release_mcp as m
from tests.test_preflight import FakeAPI, HEAD, OLD, run
from tests.test_batch import RepositoryAPI, entry

REPO = "example/project"


class Clock:
    def __init__(self):
        self.value = 0
    def __call__(self):
        return self.value
    def sleep(self, seconds):
        self.value += seconds


def snapshot(api=None, **kwargs):
    return p.inspect(REPO, api or FakeAPI(), **kwargs)


class CandidateTests(unittest.TestCase):
    def test_candidate_never_reads_release(self):
        api = FakeAPI(release=False)
        report = snapshot(api, phase="candidate", branch="main", expected_head=HEAD)
        self.assertEqual(report["phase"], "candidate")
        self.assertEqual(report["result"], "pass")
        self.assertFalse(any("/releases/" in path for path, _ in api.calls))

    def test_candidate_missing_or_partial_is_failure(self):
        for api in (FakeAPI([]), FakeAPI(total=101), FakeAPI([run(conclusion="skipped")])):
            self.assertEqual(snapshot(api, phase="candidate")["result"], "fail")

    def test_candidate_rejects_release_policy_and_wrong_commit(self):
        for kwargs in ({"required_assets": ("*.zip",)}, {"expected_tag": "v1"},
                       {"require_immutable_release": True}, {"require_release_head": True}):
            with self.assertRaises(ValueError):
                snapshot(phase="candidate", **kwargs)
        with self.assertRaises(p.ApiError):
            snapshot(expected_head=OLD)
        for value in ("x", 7, "a"*39):
            with self.assertRaises(ValueError):
                snapshot(expected_head=value)
        for branch in ("", "..", "x/.hidden", "a.lock", "x?y", "@", "a b", "-invalid"):
            with self.assertRaises(ValueError):
                snapshot(branch=branch)

    def test_candidate_cli_and_batch(self):
        with patch.object(p, "GitHub", return_value=FakeAPI()), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(p.main([REPO, "--phase", "candidate", "--branch", "main",
                                     "--expected-head", HEAD, "--json"]), 0)
            self.assertEqual(json.loads(out.getvalue())["phase"], "candidate")
        self.assertEqual(b.inspect_many([entry(REPO, {"phase": "candidate", "branch": "main",
                                                       "expected_head": HEAD})], make_api=FakeAPI)["result"], "pass")
        for policy in ({"phase": "wrong"}, {"phase": "candidate", "expected_tag": "v1"},
                       {"branch": ".."}, {"expected_head": "bad"}, {"expected_tag": ""}):
            with self.assertRaises(ValueError):
                p.validate_policy(policy)

    def test_http_responses(self):
        api = p.GitHub("valid-token")
        for body in (b"invalid JSON", b"x" * (8*1024*1024 + 1)):
            response = MagicMock()
            response.__enter__.return_value.read.return_value = body
            with patch.object(api.opener, "open", return_value=response), self.assertRaises(p.ApiError):
                api.get("/repos/example/project")
        response = MagicMock()
        response.__enter__.return_value.read.return_value = b'{"ok":true}'
        with patch.object(api.opener, "open", return_value=response):
            self.assertEqual(api.get("/repos/example/project", per_page=1), {"ok": True})
        for code in (401,403,404,429,500):
            with patch.object(api.opener, "open", side_effect=HTTPError("https://example.org", code, "secret", {}, None)):
                with self.assertRaises(p.ApiError) as caught:
                    api.get("/repos/example/project")
                self.assertEqual(caught.exception.status, code)
                self.assertNotIn("secret", str(caught.exception))
        with self.assertRaises(ValueError):
            api.get("https://example.org")

    def test_full_local_integrity_cli(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp).resolve() / "app.zip"
            target.write_bytes(b"fixture")
            api = FakeAPI(assets=[{"name": target.name, "size": 7, "state": "uploaded",
                                   "digest": "sha256:" + hashlib.sha256(b"fixture").hexdigest()}])
            with patch.object(p, "GitHub", return_value=api), contextlib.redirect_stdout(io.StringIO()) as out:
                p.main([REPO, "--verify-local-assets", temp, "--json"])
                report = json.loads(out.getvalue())
                self.assertEqual(next(x for x in report["checks"] if x["id"] == "local_asset_integrity")["status"], "pass")
            self.assertEqual(snapshot(api, verify_local_assets=target.parent)["policy"]["local_asset_verification"], True)
            with patch.object(p, "GitHub", return_value=api), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(p.main([REPO, "--verify-local-assets", str(target)]), 2)

    def test_error_and_malformed_api(self):
        for exc in (p.ApiError("absent", 404), p.ApiError("denied", 403)):
            with patch.object(p, "branch_head", side_effect=exc), self.assertRaises(p.ApiError):
                snapshot()
        with patch.object(FakeAPI, "get", return_value={}), self.assertRaises(p.ApiError):
            snapshot()
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "invalid.json"
            path.write_bytes(b"not json")
            with self.assertRaises(ValueError):
                p.load_policy(path)
            path.write_bytes(b"x" * 65537)
            with self.assertRaises(ValueError):
                p.load_policy(path)


class WatchTests(unittest.TestCase):
    def watch(self, api, **kwargs):
        clock = Clock()
        options = {"required_workflows": ["Build"], "timeout": 5, "interval": 5,
                   "clock": clock, "sleep": clock.sleep}
        options.update(kwargs)
        return w.wait_for_ci(REPO, api, **options)

    def test_pass_fail_timeout_partial(self):
        for api, expected in ((FakeAPI(), "pass"), (FakeAPI([run(conclusion="failure")]), "fail"),
                              (FakeAPI([run(conclusion="skipped")]), "fail"), (FakeAPI([]), "timeout"),
                              (FakeAPI([run(sha=OLD)]), "timeout"), (FakeAPI(total=101), "error"),
                              (FakeAPI([run(status="in_progress", conclusion=None)]), "timeout")):
            with self.subTest(expected=expected):
                self.assertEqual(self.watch(api)["result"], expected)

    def test_progress_and_head_change(self):
        api = FakeAPI([])
        def progress(seconds):
            clock.sleep(seconds)
            api.runs = [run()]
            api.total = 1
        clock = Clock()
        result = self.watch(api, timeout=10, clock=clock, sleep=progress)
        self.assertEqual(result["result"], "pass")
        self.assertEqual(result["polls"], 2)
        for sequence in ([HEAD, OLD], [HEAD, HEAD, OLD]):
            with patch.object(p, "branch_head", side_effect=sequence):
                self.assertEqual(self.watch(FakeAPI())["reason"], "head_changed")

    def test_invalid_watch_arguments(self):
        for kwargs in ({"required_workflows": []}, {"timeout": 601}, {"interval": 0},
                       {"expected_head": OLD}, {"branch": "bad branch"}):
            with self.assertRaises((ValueError, p.ApiError)):
                self.watch(FakeAPI(), **kwargs)

    def test_watch_cli_and_mcp(self):
        with patch.object(w, "api_factory", return_value=FakeAPI()), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(w.main([REPO, "--require-workflow", "Build", "--json"]), 0)
            self.assertEqual(json.loads(out.getvalue())["result"], "pass")
        with patch.object(w, "api_factory", return_value=FakeAPI()), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(w.main([REPO, "--require-workflow", "Build"]), 0)
            self.assertEqual(w.main(["bad", "--require-workflow", "Build"]), 2)
        with patch.object(b, "api_factory", return_value=FakeAPI()), patch.dict("os.environ", {"GH_PREFLIGHT_ALLOWED_REPOS": REPO}):
            self.assertEqual(m.wait_for_ci(REPO, ["Build"])["result"], "pass")
            self.assertEqual(m.wait_for_ci(REPO, ["Build"], timeout=121)["result"], "error")
            self.assertEqual(m.wait_for_ci("example/other", ["Build"])["result"], "error")

    @unittest.skipUnless(importlib.util.find_spec("mcp"), "Optional SDK absent")
    def test_mcp_registration_and_main(self):
        server = m.create_server()
        self.assertIsNotNone(server)
        with patch.object(m, "create_server") as factory:
            self.assertEqual(m.main(), 0)
            factory.return_value.run.assert_called_once_with(transport="stdio")
        with patch.object(m, "create_server", side_effect=ImportError), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(m.main(), 2)


class ComparisonReportTests(unittest.TestCase):
    def test_changes_and_missing_policy(self):
        good = snapshot(required_workflows=("Build",))
        bad = snapshot(FakeAPI([run(conclusion="failure")]))
        result = c.compare(good, bad)
        self.assertEqual(result["exit_code"], 1)
        self.assertEqual(result["counts"]["removed"], 1)
        self.assertEqual(result["counts"]["regressed"], 1)
        self.assertEqual(c.compare(bad, good)["counts"]["improved"], 1)
        self.assertEqual(c.compare(good, good)["exit_code"], 0)
        new = snapshot(required_workflows=("missing",))
        self.assertEqual(c.compare(snapshot(), new)["counts"]["regressed"], 1)

    def test_policy_change_is_flagged_even_if_green(self):
        first = snapshot(required_workflows=("Build",))
        second = snapshot(required_checks=("Unit tests",), required_workflows=("Build",))
        self.assertTrue(c.compare(first, second)["policy_changed"])

    def test_invalid_and_incomplete_snapshots(self):
        a = snapshot()
        for bad in ([], {}, {**a, "result": "error"}, {**a, "branch": "other"},
                    {**a, "phase": "candidate"}, {**a, "checks": []},
                    {**a, "checks": a["checks"]*2}, {**a, "counts": {}},
                    {**a, "checks": [{}]}):
            with self.assertRaises(ValueError):
                c.compare(a, bad)
        batch = b.inspect_many([entry(REPO)], full=True, make_api=FakeAPI)
        self.assertEqual(c.compare_reports(batch, batch)["exit_code"], 0)
        self.assertIn(REPO, h.render_report(batch))
        with self.assertRaises(ValueError):
            c.compare_reports(batch, b.inspect_many([entry("example/other")], full=True, make_api=FakeAPI))
        with self.assertRaises(ValueError):
            c.compare_reports(batch, b.inspect_many([entry(REPO)], make_api=FakeAPI))
        with self.assertRaises(ValueError):
            c.compare_reports(batch, b.inspect_many([entry("example/inaccessible")], full=True, make_api=RepositoryAPI))

    def test_ui_escapes_untrusted_data_and_no_overwrite(self):
        report = snapshot()
        report["checks"][0]["summary"] = '<script>alert("x")</script>'
        report["checks"][0]["evidence"]["label"] = "</pre><img src=x onerror=alert(1)>"
        content = h.render_report(report)
        self.assertIn("&lt;script&gt;", content)
        self.assertNotIn("<script>", content)
        self.assertNotIn("<img src=", content)
        self.assertIn("Content-Security-Policy", content)
        with tempfile.TemporaryDirectory() as temp, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            source, target = Path(temp)/"report.json", Path(temp)/"report.html"
            source.write_text(json.dumps(report), encoding="utf-8")
            self.assertEqual(h.main([str(source), "--output", str(target)]), 0)
            self.assertEqual(h.main([str(source), "--output", str(target)]), 2)
            self.assertEqual(target.read_text(encoding="utf-8"), content)
            self.assertEqual(c.main([str(source), str(source), "--json"]), 0)
            self.assertEqual(c.main([str(source), str(source)]), 0)
            self.assertEqual(c.main([str(source), "missing.json"]), 2)
            self.assertEqual(h.main(["missing.json", "--output", str(target)]), 2)

    def test_text_and_error_paths(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with patch.object(p, "GitHub", return_value=FakeAPI()):
                self.assertEqual(p.main([REPO]), 0)
                self.assertEqual(p.main([REPO, "--require-workflow", " "]), 2)
                self.assertEqual(p.main([REPO, "--expected-tag", ""]), 2)
                self.assertEqual(p.main([REPO, "--verify-local-assets", "missing-directory"]), 2)
            full = b.inspect_many([entry("example/healthy"), entry("example/inaccessible")], full=True, make_api=RepositoryAPI)
            with patch.object(b, "inspect_many", return_value=full):
                self.assertEqual(b.main([REPO]), 2)
            summary = b.inspect_many([entry("example/failing")], make_api=RepositoryAPI)
            with patch.object(b, "inspect_many", return_value=summary):
                self.assertEqual(b.main([REPO]), 1)
            self.assertEqual(b.main([]), 2)


if __name__ == "__main__":
    unittest.main()
