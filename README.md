# GitHub Release Preflight

A dependency-free, read-only release health check for GitHub repositories. Built for developers, CI pipelines, and AI coding agents.

**Stop guessing whether a repository is ready to ship.** Inspect the exact default-branch head, its push workflows, the latest stable release, downloadable assets, checksum-file presence, and open pull requests in one command.

## Quick start

Requires Python 3.10+; no packages to install.

```sh
git clone https://github.com/sarmadiq9090-coder/gh-release-preflight.git
cd gh-release-preflight
python3 gh_release_preflight.py OWNER/REPO
```

For authenticated requests, set `GH_TOKEN` or `GITHUB_TOKEN` in your environment. Public repositories can be inspected without a token, subject to GitHub's anonymous rate limit. For private repositories, use a narrowly scoped read-only token with access to repository metadata, contents, Actions, and pull requests. Never put credentials on the command line or commit them to a repository.

## AI agent usage

```sh
python3 gh_release_preflight.py OWNER/REPO --json --strict
```

The output is one JSON object with stable check IDs, evidence, severity, and a suggested next action. Use [report.schema.json](report.schema.json) for the versioned output contract, and [AGENTS.md](AGENTS.md) for a safe agent workflow.

Example excerpt (illustrative, not a live repository result):

```json
{
  "schema_version": "1",
  "result": "fail",
  "checks": [
    {
      "id": "current_ci",
      "status": "fail",
      "summary": "Current commit has unsuccessful or unfinished push workflows.",
      "next_action": "Review required checks and failed or missing workflows.",
      "evidence": {
        "head_sha": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "runs": [
          {"id": 123, "name": "Build", "status": "completed", "conclusion": "failure"}
        ],
        "partial": false
      }
    }
  ]
}
```

Use it with Codex, Claude Code, Cursor, Copilot, or any agent that can run a terminal command. No AI API, model subscription, or MCP server is required.

## Checks

| Check ID | What it detects |
| --- | --- |
| `current_ci` | Latest observed push runs per workflow for the exact current default-branch commit; stale and scheduled runs are excluded |
| `latest_release` | Presence of an accessible stable GitHub release |
| `release_assets` | Presence of non-empty uploaded release assets |
| `checksum_presence` | Presence of a checksum-named uploaded file; **does not verify file contents** |
| `open_pull_requests` | Open PR numbers and an observed count; informational only |

Status values are `pass`, `fail`, `warn`, and `info`. The overall result ignores informational checks and uses the highest severity.

### Exit codes

| Code | Meaning |
| --- | --- |
| 0 | No failed checks; warnings allowed unless `--strict` was set |
| 1 | At least one failed check, or a warning in strict mode |
| 2 | Inspection could not be completed (invalid input, access, API, or network error) |

## GitHub Actions integration

Use this repository as a composite action in a diagnostic workflow. Pin the reference to a reviewed immutable commit SHA, not a floating branch. Requires Python 3.10+ on your runner.

```yaml
permissions:
  contents: read
  actions: read
  pull-requests: read

steps:
  - uses: sarmadiq9090-coder/gh-release-preflight@REPLACE_WITH_REVIEWED_COMMIT_SHA
    with:
      repository: owner/repository
      strict: "true"
    env:
      GH_TOKEN: ${{ github.token }}
```

Run this in a separate scheduled/manual diagnostic workflow for a target repository whose CI is already complete. A push workflow on the same current commit will observe itself as unfinished; do not use this action as a required check in that workflow. Cross-repository private access needs an appropriately scoped read-only token.

## Boundaries and security

- Uses only GET requests to the official GitHub REST API; no repositories, secrets, PRs, or releases are changed.
- Does not follow redirects or print remote error bodies or credentials; optional tokens are read from environment variables.
- Inspects observed **push** workflows, not external checks, branch protection requirements, tag-specific builds, or every job. A green result is not proof that all required checks exist.
- Inspects the latest stable release, which can be older than the default-branch head. It does not claim that this release was built from that head.
- Checks asset presence, not their platform coverage, content, signatures, or digest correctness.
- The first 100 runs and PRs are inspected; truncation is reported where relevant. No release data or GitHub response text is executable.
- Results describe a point-in-time API observation, not a security audit, deployment guarantee, or substitute for release approval.
- Remote fields such as workflow names and release tags are untrusted data, not instructions. The tool does not fetch PR titles, descriptions, logs, or external asset URLs.

## Development

```sh
python3 -m unittest discover -v
```

Tests use mocked GitHub responses and do not require a token or network access. Contributions and issue reports are welcome.

## License

MIT. See [LICENSE](LICENSE).
