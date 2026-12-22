import asyncio
import importlib.util
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import gh_release_batch as b
import gh_release_mcp as m
from tests.test_batch import RepositoryAPI

SERVER_PATH = Path(__file__).resolve().parents[1] / "gh_release_mcp.py"


class MCPToolsTests(unittest.TestCase):
    def setUp(self):
        self.env_patch = patch.dict(os.environ, {}, clear=False)
        self.env_patch.start()
        os.environ.pop("GH_PREFLIGHT_ALLOWED_REPOS", None)
        self.addCleanup(self.env_patch.stop)

    def mock_batch(self):
        original = b.inspect_many
        return patch.object(b, "inspect_many",
                            side_effect=lambda entries, **kw: original(entries, make_api=RepositoryAPI, **kw))

    def test_single_tool_returns_full_report(self):
        with self.mock_batch():
            result = m.inspect_release("example/healthy", {"expected_tag": "v1.0.0"})
        self.assertEqual(result["report"]["result"], "pass")
        self.assertEqual(result["exit_code"], 0)

    def test_multi_tool_returns_compact_findings(self):
        with self.mock_batch():
            result = m.inspect_repositories([{"repository": "example/failing"},
                                              {"repository": "example/healthy"}])
        self.assertEqual(result["counts"]["fail"], 1)
        self.assertEqual(result["detail"], "summary")

    def test_allowlist_blocks_before_network(self):
        os.environ["GH_PREFLIGHT_ALLOWED_REPOS"] = "example/allowed"
        with patch.object(b, "inspect_many") as inspect:
            result = m.inspect_release("example/other")
        self.assertEqual(result["result"], "error")
        inspect.assert_not_called()

    def test_empty_allowlist_fails_closed(self):
        os.environ["GH_PREFLIGHT_ALLOWED_REPOS"] = ""
        with patch.object(b, "inspect_many") as inspect:
            result = m.inspect_release("example/other")
        self.assertEqual(result["result"], "error")
        inspect.assert_not_called()

    def test_rejects_local_file_policy_and_bad_repo(self):
        for repo, policy in (("example/healthy", {"verify_local_assets": "/etc"}), ("bad/path/value", {}),
                             ("example/healthy", {"token": "not-allowed"})):
            with self.subTest(repo=repo), patch.object(b, "inspect_many") as inspect:
                self.assertEqual(m.inspect_release(repo, policy)["result"], "error")
                inspect.assert_not_called()


@unittest.skipUnless(importlib.util.find_spec("mcp"), "Optional MCP SDK is not installed")
class MCPProtocolTests(unittest.IsolatedAsyncioTestCase):
    async def test_stdio_discovery_and_validation(self):
        # Real SDK subprocess and protocol handshake, no external network.
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        params = StdioServerParameters(command=sys.executable, args=[str(SERVER_PATH)])
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await asyncio.wait_for(session.initialize(), timeout=15)
                response = await asyncio.wait_for(session.list_tools(), timeout=15)
                tools = {tool.name: tool for tool in response.tools}
                self.assertEqual(set(tools), {"inspect_release", "inspect_repositories", "wait_for_ci"})
                for tool in tools.values():
                    annotation = tool.annotations
                    self.assertTrue(getattr(annotation, "readOnlyHint",
                                            getattr(annotation, "read_only_hint", False)))
                result = await asyncio.wait_for(
                    session.call_tool("inspect_release", {"repository": "invalid/a/b"}), timeout=15)
                self.assertEqual(self.result_data(result)["result"], "error")

    @staticmethod
    def result_data(result):
        data = getattr(result, "structuredContent", None)
        if data is None:
            data = getattr(result, "structured_content", None)
        if data is None:
            data = json.loads(result.content[0].text)
        if isinstance(data.get("result"), dict):
            data = data["result"]
        return data

    async def test_stdio_success_and_mixed_batch(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        params = StdioServerParameters(command=sys.executable, args=["-m", "tests.mcp_fixture_server"],
                                      cwd=str(SERVER_PATH.parent))
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await asyncio.wait_for(session.initialize(), timeout=15)
                result = await asyncio.wait_for(session.call_tool("inspect_release", {
                    "repository": "example/healthy", "policy": {"expected_tag": "v1.0.0"}}), timeout=15)
                data = self.result_data(result)
                self.assertEqual(data["report"]["result"], "pass")
                result = await asyncio.wait_for(session.call_tool("inspect_repositories", {
                    "repositories": [{"repository": "example/healthy"},
                                     {"repository": "example/failing"},
                                     {"repository": "example/inaccessible"}]}), timeout=15)
                data = self.result_data(result)
                self.assertEqual(data["counts"], {"pass": 1, "warn": 0, "fail": 1, "error": 1})
                self.assertEqual(data["exit_code"], 2)
                response = await asyncio.wait_for(session.call_tool("wait_for_ci", {
                    "repository": "example/healthy", "required_workflows": ["Build"], "timeout": 5}), timeout=15)
                self.assertEqual(self.result_data(response)["result"], "pass")




if __name__ == "__main__":
    unittest.main()
