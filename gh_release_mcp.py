#!/usr/bin/env python3
"""Optional local stdio MCP server for read-only GitHub release diagnostics."""
from __future__ import annotations

import os
import sys
from typing import Any

import gh_release_batch as batch
import gh_release_preflight as preflight
import gh_release_watch as watcher


def check_allowlist(entries: list[dict]) -> None:
    configured = os.environ.get("GH_PREFLIGHT_ALLOWED_REPOS")
    if configured is None:
        return
    allowed = {preflight.validate_repository(repo.strip()).lower()
               for repo in configured.split(",") if repo.strip()}
    if any(entry["repository"].lower() not in allowed for entry in entries):
        raise ValueError("Repository is outside the server's configured allowlist.")


def inspect_release(repository: str, policy: dict[str, Any] | None = None) -> dict[str, Any]:
    """Inspect one owner/repo using a read-only remote policy. Never merges, publishes, or reads local files."""
    try:
        entries = batch.validate_entries([{"repository": repository, "policy": policy if policy is not None else {}}])
        check_allowlist(entries)
        return batch.inspect_many(entries, jobs=1, full=True)["repositories"][0]
    except ValueError as exc:
        return batch.error_report(str(exc))


def inspect_repositories(repositories: list[dict[str, Any]], strict: bool = False,
                         full: bool = False, jobs: int = 2) -> dict[str, Any]:
    """Inspect 1-20 repository objects ({repository, optional policy}); compact findings by default, up to 4 workers."""
    try:
        entries = batch.validate_entries(repositories)
        check_allowlist(entries)
        return batch.inspect_many(entries, jobs=jobs, strict=strict, full=full)
    except ValueError as exc:
        return batch.error_report(str(exc))


def wait_for_ci(repository: str, required_workflows: list[str], branch: str | None = None,
                expected_head: str | None = None, timeout: int = 30, interval: int = 5) -> dict[str, Any]:
    """Wait for named push workflows on a pinned SHA (maximum 120 seconds)."""
    try:
        repo = preflight.validate_repository(repository)
        check_allowlist([{"repository": repo}])
        if type(timeout) is not int or not 5 <= timeout <= 120:
            raise ValueError("MCP timeout must be between 5 and 120 seconds.")
        return watcher.wait_for_ci(repo, batch.api_factory(), required_workflows=required_workflows,
                                   branch=branch, expected_head=expected_head, timeout=timeout, interval=interval)
    except (preflight.ApiError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return {**batch.error_report(str(exc) if isinstance(exc, (preflight.ApiError, ValueError))
                                    else "Unexpected GitHub response schema."), "exit_code": 2}


def create_server():
    # Official SDK majors 1 and 2 have different public import/annotation names.
    try:
        from mcp.server import MCPServer
    except ImportError:
        from mcp.server.fastmcp import FastMCP as MCPServer
        from mcp.types import ToolAnnotations
        annotations = ToolAnnotations(readOnlyHint=True, openWorldHint=True)
    else:
        from mcp_types import ToolAnnotations
        annotations = ToolAnnotations(read_only_hint=True, open_world_hint=True)
    server = MCPServer("GitHub Release Preflight")
    server.tool(annotations=annotations)(inspect_release)
    server.tool(annotations=annotations)(inspect_repositories)
    server.tool(annotations=annotations)(wait_for_ci)
    return server


def main() -> int:
    try:
        server = create_server()
    except ImportError:
        print("MCP SDK is missing. Install the optional MCP extra: pip install '.[mcp]'", file=sys.stderr)
        return 2
    # No HTTP listener, shell execution, write operations, or arbitrary local file access.
    server.run(transport="stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
