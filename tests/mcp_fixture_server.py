"""Test-only stdio server using deterministic fake API responses (no real network)."""
import gh_release_batch as batch
import gh_release_mcp as mcp
from tests.test_batch import RepositoryAPI

original = batch.inspect_many


def fake_inspect_many(entries, **kwargs):
    return original(entries, make_api=RepositoryAPI, **kwargs)


if __name__ == "__main__":
    batch.inspect_many = fake_inspect_many
    batch.api_factory = RepositoryAPI
    raise SystemExit(mcp.main())
