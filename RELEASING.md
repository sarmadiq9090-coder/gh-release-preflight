# Approved GitHub release automation

CI can publish a stable GitHub release only after all test, SDK, quality and UI
jobs have succeeded on the same push to `main`. PR runs have no release-write
permissions. The optional PyPI workflow remains separate and manual.

## Requesting a release

1. Select a reviewed source commit on main and obtain the SHA-256 of its
   reproducible core wheel from the completed CI quality job.
2. Open a pull request updating `.github/release-request.json` with the exact
   version, reviewed source commit and wheel SHA-256. That PR is the release
   approval. The release gate allows only listed release-control files to change
   between the approved source and candidate. Update the reviewed source and
   digest if application source changes.
3. Review and approve the PR; merge only after its own CI checks pass. The
   main-branch CI must then pass again. The gate verifies the same-run package,
   checksum manifest, SBOM (including its deterministic CycloneDX UUID), source ancestry and exact main HEAD. The signing job
   attests and verifies both wheel provenance and SBOM; only then can the isolated release job create a
   lightweight tag and publish the pre-verified assets.
4. A published version is never overwritten. A conflicting tag, incomplete
   draft, changed source, digest mismatch, failed test or unavailable evidence
   blocks publication. Inspect failures rather than bypassing the gate.
5. Replace the request when approving a new version. Do not change a release
   request to point at unreviewed code. Enable branch protection and protected
   tags where appropriate. Repository policy may restrict publishing through
   the CI token; do not weaken that policy solely to force a release.

The first reviewed request targets version 0.3.0, with an already-built
wheel digest. GitHub Releases uses the repository's short-lived workflow token;
no personal access token or registry credential is stored. PyPI requires separately
configured Trusted Publishing. The automation does not publish to PyPI.

CI artifacts are treated as data, never executed by the privileged publishing job.
A successful run is not an external security certification.
