# Quality and release assurance

The project uses selected secure development practices from the [NIST SSDF (SP 800-218)](https://csrc.nist.gov/pubs/sp/800/218/final), the [OpenSSF OSPS Baseline](https://baseline.openssf.org/), and the [Python Packaging User Guide](https://packaging.python.org/en/latest/flow/). This is an implementation-oriented checklist, **not** a certification, complete controls audit, or SLSA claim.

| Area | Verification |
| --- | --- |
| Secure development | Read-only network API, token-safe errors, fixed GitHub origin, redirects rejected, explicit policy validation, no MCP filesystem or shell tools. |
| Correctness | Offline deterministic tests for API errors, exact commit consistency, required workflow and check identities, incomplete data, local file integrity, and batch behavior. |
| UI accessibility smoke | Escaped offline HTML, failure-first ordering, expandable evidence, light/dark colors and desktop/mobile overflow checks using Chromium in CI. |
| Interoperability | JSON Schema validation; real stdio tool discovery and successful/error/mixed batch calls with fake remote data. |
| Portability | CI covers supported Python 3.10, current Python, Windows, Linux, macOS, and optional MCP SDK major versions. |
| Package quality | Two clean same-toolchain wheel builds must be byte-identical; isolated installation, SHA-256 manifest, core CycloneDX SBOM, Twine validation. |
| Static quality | Ruff correctness checks, medium-or-higher Bandit checks, and a 90% line-coverage threshold in CI. |
| Open-source hygiene | MIT, changelog, security disclosure guidance, agent instructions, roadmap; zero core runtime dependencies. |

## Release gate

All CI jobs must pass on the exact reviewed commit. Inspect the wheel and its SHA-256; publish only after maintainer approval. A standalone build artifact is not a GitHub Release or PyPI publication.

### Reproducible wheel and supply-chain records

Use Python 3.12, setuptools 84.2.1, wheel 0.48.0 and the default fixed
`SOURCE_DATE_EPOCH` used by `tools/check_package.py` (or supply the same epoch for both builds).
Identical output is verified between two clean builds within the same toolchain; this
is not a claim of reproducibility across Python, OS, or build-tool versions.
The SBOM identifies the wheel digest and its empty core runtime dependency set; it
does not inventory build tools, the host, or the optional SDK's resolved packages.
The manual release workflow requires an exact matching version tag and passing
main-branch candidate checks before building, with separate permission-scoped
attestation and optional PyPI publishing jobs. Configure the protected environment
before publishing.

## Known remaining items

- Branch protection, private vulnerability reporting, optional dependency audit and actual release signing/provenance require separate verification or maintainer action. The manual release workflow is prepared, not evidence that publishing occurred.
- The optional MCP SDK has dependencies; the zero-dependency statement applies only to the core CLI and batch scanner.
- The report and batch schema files and usage examples are repository resources, not installed wheel files.
- Local asset hashes do not establish signed provenance. For signed release verification use the official GitHub CLI.
