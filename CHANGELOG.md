# Changelog

Versions follow [Semantic Versioning](https://semver.org/). The project remains in initial development (0.x).

## [0.3.0] - Unreleased

- Add exact-branch candidate inspection, expected SHA pinning, and bounded read-only CI monitoring via CLI and MCP.
- Compare single or full batch snapshots for regressions, removed checks, and changed requirements.
- Improve terminal readability and add an offline responsive HTML readiness report with escaped evidence.
- Build two independent byte-identical wheels, generate a core CycloneDX SBOM and checksum manifest, and prepare a gated signed-artifact and optional PyPI Trusted Publishing workflow.
- Raise the CI line-coverage gate to 90% with additional negative-path tests.

- Add bounded parallel inspection of up to 20 repositories and per-repository policy manifests.
- Add an optional official-SDK-backed local MCP server and compact agent reports.
- Add installable Python wheel metadata and command entry points.
- Enforce explicit workflows, checks, release tags, assets, exact head alignment, and immutability.
- Verify local release asset sizes and digests against GitHub metadata.
- Fail closed on ambiguous workflow names, spoofed integration-qualified check names, incomplete mandatory evidence, and branch changes.
- Add cross-platform, schema, SDK, wheel, and static quality checks in CI.

## 0.1.0 - Initial source version

- Read-only GitHub release and current-commit CI inspection with JSON reports and basic composite action.
