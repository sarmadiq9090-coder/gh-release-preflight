# Quality and release assurance

The project uses selected secure development practices from the [NIST SSDF (SP 800-218)](https://csrc.nist.gov/pubs/sp/800/218/final), the [OpenSSF OSPS Baseline](https://baseline.openssf.org/), and the [Python Packaging User Guide](https://packaging.python.org/en/latest/flow/). This is an implementation-oriented checklist, **not** a certification, complete controls audit, or SLSA claim.

| Area | Verification |
| --- | --- |
| Secure development | Read-only network API, token-safe errors, fixed GitHub origin, redirects rejected, explicit policy validation, no MCP filesystem or shell tools. |
| Correctness | Offline deterministic tests for API errors, exact commit consistency, required workflow and check identities, incomplete data, local file integrity, and batch behavior. |
| Interoperability | JSON Schema validation; real stdio tool discovery and successful/error/mixed batch calls with fake remote data. |
| Portability | CI covers supported Python 3.10, current Python, Windows, Linux, macOS, and optional MCP SDK major versions. |
| Package quality | Pure-Python wheel built from pyproject.toml, isolated installation smoke tests outside the checkout, SHA-256 checksum, CI artifact. |
| Static quality | Ruff correctness checks, medium-or-higher Bandit checks, and a coverage threshold in CI. |
| Open-source hygiene | MIT, changelog, security disclosure guidance, agent instructions, roadmap; zero core runtime dependencies. |

## Release gate

All CI jobs must pass on the exact reviewed commit. Inspect the wheel and its SHA-256; publish only after maintainer approval. A standalone build artifact is not a GitHub Release or PyPI publication.

## Known remaining items

- Branch protection configuration, private vulnerability reporting, dependency audit results and release signing/provenance require separate verification or maintainer action.
- The optional MCP SDK has dependencies; the zero-dependency statement applies only to the core CLI and batch scanner.
- The report and batch schema files and usage examples are repository resources, not installed wheel files.
- Local asset hashes do not establish signed provenance. For signed release verification use the official GitHub CLI.
