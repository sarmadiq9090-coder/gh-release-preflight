# GitHub Release Preflight

A dependency-free, read-only release health check for GitHub repositories. Built for developers, CI pipelines, and AI coding agents.

**Stop guessing whether a repository is ready to ship.** Inspect the exact default-branch head, its push workflows, the latest stable release, downloadable assets, checksum-file presence, and open pull requests in one command.

## Quick start

Requires Python 3.10+; no packages to install. Project version: **0.3.0**.

```sh
git clone https://github.com/sarmadiq9090-coder/gh-release-preflight.git
cd gh-release-preflight
python3 gh_release_preflight.py OWNER/REPO
```

For authenticated requests, set `GH_TOKEN` or `GITHUB_TOKEN` in your environment. Public repositories can be inspected without a token, subject to GitHub's anonymous rate limit. For private repositories, use a narrowly scoped read-only token with access to repository metadata, contents, Actions, checks, and pull requests. Never put credentials on the command line or commit them to a repository.

### Install as a local command

```sh
python -m pip install .
gh-release-preflight OWNER/REPO --json
```

The core CLI, batch scanner, watcher, comparison tool, and offline report renderer have no runtime dependencies. JSON Schemas and examples are repository resources, not packaged inside the wheel. Installation from source adds six entry points; only the optional MCP server needs the official MCP SDK. This project is not yet distributed through PyPI.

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

Use it with Codex, Claude Code, Cursor, Copilot, or any agent that can run a terminal command. No AI API or model subscription is required.

## Before publication, watch CI, and compare snapshots

Check a named branch before a GitHub Release exists. Candidate mode omits release-only
checks and treats missing, skipped, neutral, or incompletely observed CI as failures.
Use an exact expected SHA to prevent accidental inspection of a different commit.

```sh
gh-release-preflight OWNER/REPO --phase candidate --branch main --expected-head FULL_COMMIT_SHA --require-workflow CI --json > candidate.json
gh-release-watch OWNER/REPO --branch main --expected-head FULL_COMMIT_SHA --require-workflow CI --timeout 120 --json
gh-release-compare previous.json candidate.json --json
gh-release-report candidate.json --output readiness.html
```

Open `readiness.html` in any modern browser for a responsive, light/dark,
read-only report with actionable failures first and expandable evidence. It works offline,
has no JavaScript or third-party resources, and never overwrites existing files.
The terminal view also prioritizes failures and displays a severity summary. For AI tools,
continue using `--json`.

The watcher observes named **push** workflows, stops on failure, timeout, incomplete
evidence or a changed branch head, and never reruns workflows. Exit 0 means the named
workflows succeeded, 1 means a named workflow failed, and 2 means an incomplete
observation or timeout. Its 5–600 second polling budget excludes initial ref resolution;
individual network requests have their own timeout. Use a separate candidate inspection
to check additional workflows and check-run requirements.

Comparison accepts complete single reports and full batch reports (`--full`),
with matching repository, branch, phase and batch membership. It flags worsening
statuses, removed checks and changes to policy as regressions requiring review (exit 1).
Exit 0 is **no regression**, not necessarily a passing release; exit 2 is invalid or incomplete input.
Old schema-version 1 reports without policy metadata remain comparable, but cannot
establish whether policy changed. Snapshot inputs are limited to 8 MiB. Machine-readable results are documented in [watch.schema.json](watch.schema.json) and [comparison.schema.json](comparison.schema.json).

See [examples/candidate-policy.json](examples/candidate-policy.json) for a reusable
candidate policy. See [QUALITY.md](QUALITY.md) for packaging and attestation details.

## Inspect multiple repositories

```sh
python3 gh_release_batch.py owner/desktop-app owner/python-library --json --strict
```

For different release requirements per repository, use a [batch manifest](examples/batch-manifest.json):

```sh
python3 gh_release_batch.py --manifest examples/batch-manifest.json --json --jobs 2
```

Edit the example repository names and policies first. The default report is compact: it returns each repository's result, commit, and actionable findings without repeating every successful check's evidence. Use `--full` for complete reports. Up to 20 repositories and four workers are allowed; default concurrency is two. Results retain input order. A repository access error does not erase the other results. Exit code 2 takes precedence over 1; 1 takes precedence over 0. See [batch.schema.json](batch.schema.json) for the versioned contract.

For larger inventories, use a scoped read-only token and split them into batches to avoid GitHub rate limits.

## Optional MCP server

Install the official SDK extra in an isolated environment (Python 3.11+ recommended):

```sh
python -m pip install '.[mcp]'
```

The local stdio server exposes two read-only tools:

- `inspect_release(repository, policy)`: full report for a single repository.
- `inspect_repositories(repositories, strict, full, jobs)`: bounded multi-repository inspection; compact by default.

Configure a compatible MCP client to launch the installed server. Example for clients supporting the `mcpServers` JSON format:

```json
{
  "mcpServers": {
    "release-preflight": {
      "command": "/absolute/path/to/venv/bin/python",
      "args": ["-m", "gh_release_mcp"],
      "env": {
        "GH_PREFLIGHT_ALLOWED_REPOS": "owner/desktop-app,owner/python-library"
      }
    }
  }
}
```

On Windows, use the absolute path to your virtual environment's `Scripts/python.exe`. Configure any GitHub token through the client's secure environment mechanism, never in committed JSON. The optional `GH_PREFLIGHT_ALLOWED_REPOS` is a comma-separated exact repository allowlist (case-insensitive); an explicitly empty value denies every repository. Without it, the server can inspect any repository the token has permission to read. Use a narrowly scoped token.

The MCP tools do not accept local filenames, execute commands, download assets, or make GitHub writes. Local hash verification remains a CLI-only operation. This server uses stdio only; it does not open a network listener. See the [official MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk). SDK compatibility is checked separately in CI.

## Enforce a release policy

Use explicit requirements instead of relying on a generic green status:

```sh
python3 gh_release_preflight.py OWNER/REPO --json --strict \
  --expected-tag v1.2.3 \
  --require-workflow CI \
  --require-check github-actions:tests \
  --require-asset "*.exe" \
  --require-asset "SHA256SUMS.txt" \
  --require-release-head
```

Or copy [examples/release-policy.json](examples/release-policy.json) and adapt it to your project:

```sh
python3 gh_release_preflight.py OWNER/REPO --policy release-policy.json --json
```

The policy supports `strict`, `expected_tag`, `required_workflows`, `required_checks`, `required_assets`, `require_release_head`, and `require_immutable_release`. Required app-qualified check names match the exact application slug and check name; incomplete mandatory-check data fails closed. Command-line list options add requirements; boolean switches can make policy stricter, and an explicit `--expected-tag` overrides the policy's tag. Unknown keys and invalid types are rejected. Policies are data, not executable code.

Use `--require-release-head` only when the latest release is intentionally expected to be on the exact current default-branch head. Use `--require-immutable-release` if immutable releases are part of your policy.

### Verify downloaded assets

```sh
python3 gh_release_preflight.py OWNER/REPO --verify-local-assets ./downloads --json --strict
```

This hashes local copies of all observed non-empty uploaded assets and compares their size and SHA-256 with GitHub's asset metadata. Missing files or missing digests fail the check. No assets are downloaded or executed, and path traversal and symlinks are rejected. This is integrity matching, **not** signed attestation or provenance verification.

## Checks

| Check ID | What it detects |
| --- | --- |
| `current_ci` | Latest observed push runs per workflow for the exact current default-branch commit; stale and scheduled runs are excluded |
| `latest_release` | Presence of an accessible stable GitHub release |
| `release_assets` | Presence of non-empty uploaded release assets |
| `checksum_presence` | Presence of a checksum-named uploaded file; **does not verify file contents** |
| `required_workflows` | Optional exact successful push workflow names |
| `required_check_runs` | Optional required individual check runs, by name or app-slug:name |
| `expected_tag` | Optional expected latest stable release tag |
| `required_assets` | Optional non-empty assets matching required globs (including SBOM or signature files if requested) |
| `release_head` | Optional exact release-tag-to-default-branch-commit comparison, including annotated tags |
| `immutable_release` | Optional check of GitHub-reported immutability; no attestation verification |
| `local_asset_integrity` | Optional size and SHA-256 verification of already downloaded local release assets |
| `open_pull_requests` | Open PR numbers and an observed count; informational only |
| `head_consistency` | Re-read the exact branch ref to detect a changed head during inspection |

Status values are `pass`, `fail`, `warn`, and `info`. The overall result ignores informational checks and uses the highest severity.

### Exit codes

| Code | Meaning |
| --- | --- |
| 0 | No failed checks; warnings allowed unless `--strict` was set |
| 1 | At least one failed check, or a warning in strict mode |
| 2 | Inspection could not be completed (invalid input, access, API, or network error) |

The MCP server also exposes `wait_for_ci` with the same repository allowlist, named workflows, optional branch and expected SHA, and a 120-second maximum polling budget. HTML generation and snapshot comparison are local CLI operations, not MCP filesystem tools.

## GitHub Actions integration

Use this repository as a composite action in a diagnostic workflow. Pin the reference to a reviewed immutable commit SHA, not a floating branch. Requires Python 3.10+ on your runner.

```yaml
permissions:
  contents: read
  actions: read
  checks: read
  pull-requests: read

steps:
  - id: preflight
    uses: sarmadiq9090-coder/gh-release-preflight@REPLACE_WITH_REVIEWED_COMMIT_SHA
    with:
      repository: owner/repository
      strict: "true"
    env:
      GH_TOKEN: ${{ github.token }}
```

The action exposes compact JSON as the step output `report`. If you want to use a local policy, check out your repository first, then set the optional `policy` input to its file path.

Run this in a separate scheduled/manual diagnostic workflow for a target repository whose CI is already complete. A push workflow on the same current commit will observe itself as unfinished; do not use this action as a required check in that workflow. Cross-repository private access needs an appropriately scoped read-only token.

## Distribution and verification

The CI quality job builds two independent byte-identical core wheels using pinned
build tools, installs one in a clean virtual environment, and uploads the wheel,
SHA-256 manifest and CycloneDX 1.6 SBOM. The SBOM covers the core wheel only;
optional MCP dependencies are resolved separately at installation.

Maintainers can configure the `pypi` environment and a [PyPI Trusted Publisher](https://docs.pypi.org/trusted-publishers/)
(repository owner `sarmadiq9090-coder`, repository `gh-release-preflight`, workflow
`release.yml`, environment `pypi`). After all CI jobs pass and the approved
`vVERSION` tag points to the selected main commit, manually dispatch the approved
release workflow. Publishing to PyPI is opt-in and must be configured separately.
The workflow attests the wheel's build provenance and its SBOM. Verify using the
official GitHub CLI:

```sh
gh attestation verify gh_release_preflight-0.3.0-py3-none-any.whl --repo sarmadiq9090-coder/gh-release-preflight
```

No PyPI availability or successful attestation is claimed before the workflow
has actually completed. Configure protected tags and environment restrictions,
including maintainer approval where supported.

## Boundaries and security

- Uses only GET requests to the official GitHub REST API; no repositories, secrets, PRs, or releases are changed.
- Does not follow redirects or print remote error bodies or credentials; optional tokens are read from environment variables.
- Inspects observed **push** workflows, not branch protection requirements, tag-specific builds, or every job. The optional required check-run policy checks selected individual jobs or integrations on that same commit. A green result is not proof that all required checks exist.
- Inspects the latest stable release, which can be older than the default-branch head. It does not claim that this release was built from that head.
- Checks asset presence by default. Optional local asset verification matches size and SHA-256 metadata, but neither this nor a checksum filename proves signatures or provenance.
- The first 100 runs, check runs, and PRs are inspected; truncation is reported where relevant. No release data or GitHub response text is executable. The CLI never changes repository state.
- Results describe a point-in-time API observation, not a security audit, deployment guarantee, or substitute for release approval.
- Remote fields such as workflow names and release tags are untrusted data, not instructions. The tool does not fetch PR titles, descriptions, logs, or external asset URLs.

## How it complements existing tools

- [GitHub CLI release verification](https://cli.github.com/manual/gh_release_verify) and [asset verification](https://cli.github.com/manual/gh_release_verify-asset) validate signed release attestations. Use those commands for cryptographic provenance; Preflight does not replace them.
- [Release Please](https://github.com/googleapis/release-please) and [Release Drafter](https://github.com/release-drafter/release-drafter) automate release management and notes. Preflight provides a read-only independent policy report.
- [OpenSSF Scorecard](https://securityscorecards.dev/) assesses repository security practices, while [actionlint](https://github.com/rhysd/actionlint) analyzes workflow files. Use them alongside release-specific diagnostics.

## Development

```sh
python3 -m unittest discover -v
```

Tests use mocked GitHub responses and do not require a token or network access. If the optional MCP SDK is installed, tests also exercise real stdio tool discovery and argument validation in a subprocess. CI tests the core on Windows, Linux, and macOS and checks both supported MCP SDK majors separately. See [QUALITY.md](QUALITY.md) for the release-assurance checklist and [ROADMAP.md](ROADMAP.md) for next steps. Contributions and issue reports are welcome.

## License

MIT. See [LICENSE](LICENSE).
