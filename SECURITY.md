# Security policy

## Reporting a vulnerability

For security concerns, please contact the repository maintainer through GitHub's private vulnerability reporting feature if enabled. If private reporting is unavailable, open an issue containing only a non-sensitive request for a private contact channel. Do not publish credentials, private repository details, or exploit data.

## Scope

The tool uses read-only GitHub REST requests and optional local hash checking. The MCP adapter runs locally over stdio and accepts only repository names and inline release policies. It offers no shell execution, repository modification, arbitrary file reading, or network listener.

Use least-privilege read-only tokens and the optional MCP repository allowlist. Credentials must never be included in issue reports, tool arguments, manifests, or repository configuration.
