# Changelog

Versions follow [Semantic Versioning](https://semver.org/). The project remains in initial development (0.x).

## [0.3.0] - Unreleased

- Add bounded parallel inspection of up to 20 repositories and per-repository policy manifests.
- Add an optional official-SDK-backed local MCP server and compact agent reports.
- Add installable Python wheel metadata and command entry points.
- Enforce explicit workflows, checks, release tags, assets, exact head alignment, and immutability.
- Verify local release asset sizes and digests against GitHub metadata.
- Fail closed on ambiguous workflow names, spoofed integration-qualified check names, incomplete mandatory evidence, and branch changes.
- Add cross-platform, schema, SDK, wheel, and static quality checks in CI.

## 0.1.0 - Initial source version

- Read-only GitHub release and current-commit CI inspection with JSON reports and basic composite action.
