import contextlib
import hashlib
import io
import json
import tempfile
from pathlib import Path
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
    def __init__(self, runs=None, release=True, assets=None, total=None, checks=None, tag_sha=HEAD, annotated=False, immutable=False):
        self.runs = [run()] if runs is None else runs
        self.release = release
        self.assets = assets if assets is not None else [
            {"name": "app.zip", "state": "uploaded", "size": 10},
            {"name": "SHA256SUMS.txt", "state": "uploaded", "size": 10},
        ]
        self.total = len(self.runs) if total is None else total
        self.calls = []
        self.checks = checks if checks is not None else [
            {"name": "Unit tests", "head_sha": HEAD, "status": "completed",
             "conclusion": "success", "app": {"slug": "github-actions"}}]
        self.tag_sha = tag_sha
        self.annotated = annotated
        self.immutable = immutable

    def get(self, path, **params):
        self.calls.append((path, params))
        if path.endswith("/git/ref/heads/main"):
            return {"ref": "refs/heads/main", "object": {"type": "commit", "sha": HEAD}}
        if path.endswith("/actions/runs"):
            return {"workflow_runs": self.runs, "total_count": self.total}
        if path.endswith("/check-runs"):
            return {"check_runs": self.checks, "total_count": len(self.checks)}
        if "/git/ref/tags/" in path:
            return {"object": {"type": "tag", "sha": OLD} if self.annotated else
                    {"type": "commit", "sha": self.tag_sha}}
        if "/git/tags/" in path:
            return {"object": {"type": "commit", "sha": self.tag_sha}}
        if path.endswith("/releases/latest"):
            if not self.release:
                raise p.ApiError("Not found", 404)
            return {"tag_name": "v1.0.0", "published_at": "2026-01-01", "assets": self.assets, "immutable": self.immutable}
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
        self.assertIn(("/repos/example/project/actions/runs",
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

    def test_required_workflow_success(self):
        report = p.inspect("example/project", FakeAPI(), required_workflows=("Build",))
        self.assertEqual(self.check(report, "required_workflows")["status"], "pass")

    def test_required_workflow_missing(self):
        report = p.inspect("example/project", FakeAPI(), required_workflows=("Security",))
        self.assertEqual(report["result"], "fail")
        self.assertEqual(self.check(report, "required_workflows")["evidence"]["not_successful"], ["Security"])

    def test_required_workflow_skipped(self):
        report = p.inspect("example/project", FakeAPI([run(conclusion="skipped")]),
                           required_workflows=("Build",))
        self.assertEqual(self.check(report, "required_workflows")["status"], "fail")

    def test_expected_release_tag(self):
        report = p.inspect("example/project", FakeAPI(), expected_tag="v1.0.0")
        self.assertEqual(self.check(report, "expected_tag")["status"], "pass")
        report = p.inspect("example/project", FakeAPI(), expected_tag="v2.0.0")
        self.assertEqual(report["result"], "fail")

    def test_required_asset_globs(self):
        report = p.inspect("example/project", FakeAPI(), required_assets=("*.zip", "SHA256*"))
        self.assertEqual(self.check(report, "required_assets")["status"], "pass")
        report = p.inspect("example/project", FakeAPI(), required_assets=("*.exe",))
        self.assertEqual(report["result"], "fail")

    def test_required_assets_empty_or_missing_release(self):
        for api in (FakeAPI(release=False), FakeAPI(assets=[
                {"name": "app.zip", "state": "uploaded", "size": 0}])):
            with self.subTest(api=api):
                report = p.inspect("example/project", api, required_assets=("*.zip",))
                self.assertEqual(self.check(report, "required_assets")["status"], "fail")

    def test_expected_tag_missing_release(self):
        report = p.inspect("example/project", FakeAPI(release=False), expected_tag="v1.0.0")
        self.assertEqual(self.check(report, "expected_tag")["status"], "fail")

    def test_policy_cli(self):
        with patch.object(p, "GitHub", return_value=FakeAPI()):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = p.main(["example/project", "--json", "--strict", "--expected-tag", "v1.0.0",
                               "--require-workflow", "Build", "--require-asset", "*.zip"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(buf.getvalue())["result"], "pass")

    def test_required_check_names_and_apps(self):
        report = p.inspect("example/project", FakeAPI(),
                           required_checks=("Unit tests", "github-actions:Unit tests"))
        self.assertEqual(self.check(report, "required_check_runs")["status"], "pass")
        report = p.inspect("example/project", FakeAPI(), required_checks=("other:Unit tests",))
        self.assertEqual(report["result"], "fail")

    def test_required_check_ambiguity_fails(self):
        api = FakeAPI(checks=[
            {"name": "Unit tests", "head_sha": HEAD, "status": "completed", "conclusion": "success"},
            {"name": "Unit tests", "head_sha": HEAD, "status": "completed", "conclusion": "failure"}])
        report = p.inspect("example/project", api, required_checks=("Unit tests",))
        self.assertEqual(report["result"], "fail")

    def test_required_check_stale_not_accepted(self):
        api = FakeAPI(checks=[{"name": "Unit tests", "head_sha": OLD, "status": "completed",
                               "conclusion": "success"}])
        report = p.inspect("example/project", api, required_checks=("Unit tests",))
        self.assertEqual(report["result"], "fail")

    def test_release_head_lightweight_and_annotated(self):
        for annotated in (False, True):
            with self.subTest(annotated=annotated):
                report = p.inspect("example/project", FakeAPI(annotated=annotated),
                                   require_release_head=True)
                self.assertEqual(self.check(report, "release_head")["status"], "pass")

    def test_release_head_mismatch(self):
        report = p.inspect("example/project", FakeAPI(tag_sha=OLD), require_release_head=True)
        self.assertEqual(report["result"], "fail")

    def test_missing_release_head(self):
        report = p.inspect("example/project", FakeAPI(release=False), require_release_head=True)
        self.assertEqual(report["result"], "fail")

    def test_local_asset_digest_and_corruption(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp).resolve()
            path = directory / "app.zip"
            data = b"example"
            path.write_bytes(data)
            asset = {"name": "app.zip", "size": len(data), "state": "uploaded",
                     "digest": "sha256:" + hashlib.sha256(data).hexdigest()}
            self.assertEqual(p.verify_local_asset(asset, directory)["status"], "pass")
            path.write_bytes(b"corrupt")
            self.assertEqual(p.verify_local_asset(asset, directory)["reason"], "digest_mismatch")
            path.write_bytes(b"x")
            self.assertEqual(p.verify_local_asset(asset, directory)["reason"], "size_mismatch")

    def test_local_asset_traversal_and_missing_digest(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp).resolve()
            asset = {"name": "../outside", "size": 10, "digest": "sha256:" + "a" * 64}
            self.assertEqual(p.verify_local_asset(asset, directory)["reason"], "unsafe_asset_name")
            self.assertEqual(p.verify_local_asset({"name": "app.zip"}, directory)["reason"],
                             "missing_sha256_digest")
            asset["name"] = "missing.zip"
            self.assertEqual(p.verify_local_asset(asset, directory)["reason"], "missing_or_unsafe_local_file")

    def test_local_asset_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp).resolve()
            target = directory / "target"
            target.write_bytes(b"x")
            link = directory / "link"
            try:
                link.symlink_to(target)
            except (OSError, NotImplementedError):
                self.skipTest("Symlink creation unavailable")
            result = p.verify_local_asset({"name": "link", "size": 1,
                "digest": "sha256:" + hashlib.sha256(b"x").hexdigest()}, directory)
            self.assertEqual(result["reason"], "missing_or_unsafe_local_file")

    def test_policy_file_and_cli(self):
        with tempfile.TemporaryDirectory() as temp:
            policy = Path(temp) / "policy.json"
            policy.write_text(json.dumps({"strict": True, "expected_tag": "v1.0.0",
                "required_assets": ["*.zip"], "required_checks": ["Unit tests"],
                "require_release_head": True}))
            with patch.object(p, "GitHub", return_value=FakeAPI()):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    code = p.main(["example/project", "--json", "--policy", str(policy),
                                   "--require-workflow", "Build"])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out.getvalue())["result"], "pass")

    def test_policy_rejects_unknown_and_duplicate_keys(self):
        with tempfile.TemporaryDirectory() as temp:
            policy = Path(temp) / "policy.json"
            for data in ('{"strict":"yes"}', '{"unknown":true}', '{"strict":true,"strict":false}',
                         '{"required_assets":[42]}', '[]'):
                policy.write_text(data)
                with self.subTest(data=data), self.assertRaises(ValueError):
                    p.load_policy(policy)

    def test_invalid_token_not_echoed(self):
        with self.assertRaises(p.ApiError) as caught:
            p.GitHub("secret-token\ninvalid")
        self.assertNotIn("secret-token", str(caught.exception))

    def test_immutable_policy_does_not_claim_attestation(self):
        report = p.inspect("example/project", FakeAPI(immutable=True), require_immutable_release=True)
        check = self.check(report, "immutable_release")
        self.assertEqual(check["status"], "pass")
        self.assertFalse(check["evidence"]["attestation_verified"])
        report = p.inspect("example/project", FakeAPI(), require_immutable_release=True)
        self.assertEqual(report["result"], "fail")

    def test_app_qualified_check_cannot_be_spoofed_by_name(self):
        api = FakeAPI(checks=[{"name": "github-actions:Unit tests", "head_sha": HEAD,
                               "status": "completed", "conclusion": "success",
                               "app": {"slug": "untrusted-app"}}])
        report = p.inspect("example/project", api, required_checks=("github-actions:Unit tests",))
        self.assertEqual(report["result"], "fail")

    def test_duplicate_required_workflows_must_all_pass(self):
        api = FakeAPI([run(1), run(2, conclusion="skipped", workflow=2)])
        report = p.inspect("example/project", api, required_workflows=("Build",))
        self.assertEqual(self.check(report, "required_workflows")["status"], "fail")

    def test_partial_required_workflows_fail_closed(self):
        report = p.inspect("example/project", FakeAPI(total=101), required_workflows=("Build",))
        self.assertEqual(self.check(report, "required_workflows")["status"], "fail")

    def test_partial_required_check_runs_fail_closed(self):
        api = FakeAPI()
        original = api.get
        def partial(path, **params):
            result = original(path, **params)
            if path.endswith("/check-runs"):
                result["total_count"] = 101
            return result
        api.get = partial
        report = p.inspect("example/project", api, required_checks=("Unit tests",))
        self.assertEqual(self.check(report, "required_check_runs")["status"], "fail")

    def test_head_change_fails_closed(self):
        api = FakeAPI()
        original = api.get
        heads = iter([HEAD, OLD])
        def changing(path, **params):
            if path.endswith("/git/ref/heads/main"):
                return {"ref": "refs/heads/main", "object": {"type": "commit", "sha": next(heads)}}
            return original(path, **params)
        api.get = changing
        report = p.inspect("example/project", api)
        self.assertEqual(self.check(report, "head_consistency")["status"], "fail")

    def test_wrong_ref_not_accepted(self):
        api = FakeAPI()
        original = api.get
        def wrong_ref(path, **params):
            if path.endswith("/git/ref/heads/main"):
                return {"ref": "refs/tags/main", "object": {"type": "commit", "sha": HEAD}}
            return original(path, **params)
        api.get = wrong_ref
        with self.assertRaises(p.ApiError):
            self.report(api)

    def test_http_truncated_response_sanitized(self):
        import http.client
        api = p.GitHub()
        with patch.object(api.opener, "open", side_effect=http.client.IncompleteRead(b"sensitive")):
            with self.assertRaises(p.ApiError) as caught:
                api.get("/repos/example/project")
        self.assertNotIn("sensitive", str(caught.exception))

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
