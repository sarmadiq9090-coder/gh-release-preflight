# Roadmap

The project focuses on deterministic, read-only release decisions for humans and coding agents. It intentionally complements GitHub CLI, Release Please, OpenSSF Scorecard and actionlint rather than reimplementing them.

## Prioritized next steps

1. A separate candidate-release phase that can inspect an exact commit before the first release.
2. Bounded CI polling pinned to the expected commit, with pending/timeout states.
3. Compare reports and detect regressions across repository portfolios.
4. Optional integration with official GitHub CLI signed attestation verification.
5. GitHub job-summary Markdown output and reusable policy examples for common ecosystems.
6. Publish a signed, reproducible wheel with SBOM and official provenance after reviewing and approving the release.

Priorities reflect independent security, quality and product review. No particular release date or certification is promised.
