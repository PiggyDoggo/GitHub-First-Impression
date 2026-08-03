# Publishing

GitHub First Impression is distributed on production PyPI as `github-first-impression`. Install it with:

```bash
pipx install github-first-impression
```

or:

```bash
python -m pip install github-first-impression
```

This document describes the maintainer release process. Users do not need publishing credentials or access to the repository's release environments.

## Trusted Publishing

Both package-index workflows use OpenID Connect (OIDC) Trusted Publishing. GitHub Actions requests a short-lived identity, and the package index verifies the repository, workflow, and GitHub Environment. No PyPI API token or GitHub API token is required for publishing, and no long-lived publishing credential is stored in the repository or GitHub Actions secrets.

The configured identities are:

| Target | Package | Workflow | GitHub Environment |
| --- | --- | --- | --- |
| TestPyPI | `github-first-impression` | `publish-testpypi.yml` | `testpypi` |
| PyPI | `github-first-impression` | `publish-pypi.yml` | `pypi` |

Both use GitHub owner `PiggyDoggo` and repository `GitHub-First-Impression`.

Trusted Publishing authenticates a release workflow. It does not certify package correctness, security, dependency safety, or legal compliance.

## TestPyPI workflow

`publish-testpypi.yml` is manual and exists to validate a new distribution before production release when needed. The workflow tests the package, builds wheel and sdist files, runs strict Twine metadata checks, and passes only those artifacts to an isolated OIDC publish job.

TestPyPI and production PyPI are separate indexes. Installing the supported public release should use production PyPI, not TestPyPI.

## Production PyPI workflow

`publish-pypi.yml` runs only when a non-draft, non-prerelease GitHub Release with a `v`-prefixed tag is published. It:

1. Checks out the exact Release tag.
2. Requires the tag version to match the package version.
3. Runs the complete offline test suite.
4. Builds wheel and sdist files.
5. Runs `twine check --strict`.
6. Passes the distributions to an isolated publish job.
7. Publishes through the protected `pypi` Environment and OIDC.

The publish job does not checkout or execute repository code and has only the permissions required for Trusted Publishing.

## Release checklist

Before publishing a new version:

1. Increase the single package version source.
2. Update `CHANGELOG.md` without claiming the version is already published.
3. Run the complete tests, build, strict Twine checks, and a clean wheel installation.
4. Merge the reviewed release-preparation pull request.
5. Create and push a new annotated tag that points to the intended main commit.
6. Create a formal GitHub Release from that existing tag.
7. Approve the protected production deployment when required.
8. Verify both files through the PyPI JSON API and install the exact version from production PyPI in a clean environment.

Do not manually upload the same files after the workflow succeeds.

## Immutable versions

PyPI and TestPyPI do not allow an uploaded distribution version to be overwritten. Every release needs a new version and matching tag. If a workflow partially uploads a version, inspect the index before taking any action; do not hide the state with `skip-existing` or move an existing tag.
