# Roadmap

The project focuses on deterministic, read-only release decisions for humans and
coding agents, complementing GitHub CLI, Release Please, OpenSSF Scorecard and
actionlint.

## Implemented in the unreleased 0.3.0 candidate

- Candidate-phase exact-commit inspection and bounded CI watching.
- Offline single and full batch comparison, including policy-change detection.
- Responsive offline HTML and clearer terminal output.
- Reproducible core wheel checks, CycloneDX SBOM, and a gated attestation and optional PyPI workflow.
- A higher coverage gate and expanded failure-path tests.

## Next steps

- Verify signed attestations with the official GitHub CLI and configure Trusted Publishing after maintainer approval.
- Add optional dependency inventory for a specific installed MCP environment.
- Add more ecosystem-specific policy examples and job-summary output if useful.

Release dates, registry availability and certification are not promised.
