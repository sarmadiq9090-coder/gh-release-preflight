import contextlib
import io
import json
import unittest
from unittest.mock import patch

import gh_release_preflight as p

HEAD = "a" * 40
OLD = "b" * 40


def run(id=1, sha=HEAD, status="completed", conclusion="success", workflow=1, event="push"):
    return dict(id=id, workflow_id=workflow, head_sha=sha, status=status,
                conclusion=conclusion, event=event, created_at=f"2026-01-{id:02}T00:00:00Z",
                name="Build")


class FakeAPI:
    def __init__(self, runs=None, release=True, assets=None, total=None):
        self.runs = [run()] if runs is None else runs
        self.release = release
        self.assets = assets if assets is not None else [
            {"name": "app.zip", "state": "uploaded", "size": 10},
            {"name": "SHA256SUMS.txt", "state": "uploaded", "size": 10},
        ]
        self.total = len(self.runs) if total is None else total
        self.calls = []

    def get(self, path, **params):
        self.calls.append((path, params))
        if path.endswith("/commits/main"):
            return {"sha": HEAD}
        if path.endswith("/actions/runs"):
            return {"workflow_runs": self.runs, "total_count": self.total}
        if path.endswith("/releases/latest"):
            if not self.release:
                raise p.ApiError("Not found", 404)
            return {"tag_name": "v1.0.0", "published_at": "2026-01-01", "assets": self.assets}
        if path.endswith("/pulls"):
            return [{"number": 7}]
        return {"default_branch": "main"}


class PreflightTests(unittest.TestCase):
    def report(self, api=None):
        return p.inspect("example/project", api or FakeAPI())

    def check(self, report, check_id):
        return next(c for c in report["checks"] if c["id"] == check_id)

    def test_healthy(self):
        report = self.report()
        self.assertEqual(report["result"], "pass")
        self.assertEqual(report["schema_version"], "1")
        self.assertFalse(self.check(report, "checksum_presence")["evidence"]["verified"])

    def test_current_failure_blocks(self):
        self.assertEqual(self.report(FakeAPI([run(conclusion="failure")]))["result"], "fail")

    def test_pending_blocks(self):
        self.assertEqual(self.report(FakeAPI([run(status="in_progress", conclusion=None)]))["result"], "fail")

    def test_stale_success_not_accepted(self):
        self.assertEqual(self.report(FakeAPI([run(sha=OLD)]))["result"], "warn")

    def test_scheduled_run_not_accepted(self):
        self.assertEqual(self.report(FakeAPI([run(event="schedule")]))["result"], "warn")

    def test_newest_run_wins_per_workflow(self):
        api = FakeAPI([run(1, conclusion="failure"), run(2)])
        self.assertEqual(self.report(api)["result"], "pass")
        api = FakeAPI([run(1), run(2, conclusion="failure")])
        self.assertEqual(self.report(api)["result"], "fail")

    def test_neutral_and_skipped_are_not_green(self):
        api = FakeAPI([run(1), run(2, conclusion="skipped", workflow=2)])
        self.assertEqual(self.report(api)["result"], "warn")
        self.assertEqual(self.report(FakeAPI([run(conclusion="neutral")]))["result"], "warn")

    def test_pagination_warns(self):
        self.assertEqual(self.report(FakeAPI(total=101))["result"], "warn")

    def test_missing_release(self):
        self.assertEqual(self.report(FakeAPI(release=False))["result"], "warn")

    def test_missing_assets_and_hashes(self):
        report = self.report(FakeAPI(assets=[]))
        self.assertEqual(self.check(report, "release_assets")["status"], "warn")
        self.assertEqual(self.check(report, "checksum_presence")["status"], "warn")

    def test_empty_checksum_not_accepted(self):
        report = self.report(FakeAPI(assets=[
            {"name": "SHA256SUMS.txt", "state": "uploaded", "size": 0}]))
        self.assertEqual(self.check(report, "checksum_presence")["status"], "warn")

    def test_open_prs_are_informational(self):
        self.assertEqual(self.check(self.report(), "open_pull_requests")["status"], "info")

    def test_invalid_repository(self):
        for repo in ["https://evil.example/x", "a/..", "a/b/c", "a/b?token=x"]:
            with self.subTest(repo=repo), self.assertRaises(ValueError):
                p.inspect(repo, FakeAPI())

    def test_api_request_scope(self):
        api = FakeAPI()
        self.report(api)
        self.assertIn((" /repos/example/project/actions/runs".strip(),
                       {"branch": "main", "event": "push", "head_sha": HEAD, "per_page": 100}), api.calls)
        self.assertTrue(all(path.startswith("/repos/example/project") for path, _ in api.calls))

    def test_terminal_labels_sanitized(self):
        self.assertEqual(p.clean("Build\x1b[31m\nTest"), "Build?[31m?Test")

    def test_cli_json_and_strict(self):
        with patch.object(p, "GitHub", return_value=FakeAPI(release=False)):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                exit_code = p.main(["example/project", "--json", "--strict"])
            self.assertEqual(exit_code, 1)
            self.assertEqual(json.loads(buf.getvalue())["result"], "warn")

    def test_cli_error_structured(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = p.main(["bad/repo/path", "--json"])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(buf.getvalue())["result"], "error")

    def test_redirect_rejected(self):
        handler = p.NoRedirect()
        self.assertIsNone(handler.redirect_request(None, None, 302, "", {}, "https://example.org"))

    def test_http_error_is_not_missing_release(self):
        api = FakeAPI()
        original = api.get

        def forbidden(path, **params):
            if path.endswith("/releases/latest"):
                raise p.ApiError("Forbidden", 403)
            return original(path, **params)

        api.get = forbidden
        with self.assertRaises(p.ApiError):
            self.report(api)


if __name__ == "__main__":
    unittest.main()
