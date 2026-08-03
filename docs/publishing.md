# Trusted Publishing setup

GitHub First Impression is preparing to publish Python distributions with PyPI Trusted Publishing. No long-lived PyPI API token or GitHub API token is needed. GitHub Actions requests a short-lived OpenID Connect (OIDC) identity, and the package index verifies that identity against an exact repository, workflow, and environment configuration.

TestPyPI and PyPI are separate services. Maintainers must register accounts and configure a pending trusted publisher independently on each site. Do not store account passwords, recovery codes, or API tokens in this repository or in GitHub Actions secrets.

## Exact publisher values

Use these values when creating the pending publishers:

| Setting | TestPyPI | PyPI |
| --- | --- | --- |
| Package/project name | `github-first-impression` | `github-first-impression` |
| GitHub owner | `PiggyDoggo` | `PiggyDoggo` |
| Repository | `GitHub-First-Impression` | `GitHub-First-Impression` |
| Workflow filename | `publish-testpypi.yml` | `publish-pypi.yml` |
| GitHub environment | `testpypi` | `pypi` |

On TestPyPI, sign in at `https://test.pypi.org/`, open account publishing settings, and add a pending trusted publisher using the TestPyPI column. On PyPI, sign in at `https://pypi.org/`, open account publishing settings, and add a separate pending trusted publisher using the PyPI column. The package name is normalized by the indexes, but enter the canonical spelling shown above.

Create matching GitHub Environments named `testpypi` and `pypi` in the repository settings. Environment protection rules and required reviewers are optional policy controls; they do not require publishing credentials.

## TestPyPI workflow

`publish-testpypi.yml` is manual only. After this workflow exists on the default branch and the TestPyPI pending publisher is configured, an authorized maintainer can open the repository's Actions page, choose **Publish to TestPyPI**, select **Run workflow**, and confirm the intended branch. The build job tests, builds, and checks distributions before the isolated publish job obtains an OIDC identity.

Trusted Publishing was verified by publishing version 0.2.0 to TestPyPI and installing it in a clean environment. Do not run the workflow again for 0.2.0 because package-index release files are immutable.

## Production PyPI workflow

`publish-pypi.yml` runs only when a future, non-draft, non-prerelease GitHub Release with a `v`-prefixed tag is published. It checks out that exact tag and requires the tag without `v` to equal the package version. The already published GitHub Release v0.2.0 predates this workflow and will not trigger it retroactively.

The PyPI pending publisher must be configured before publishing the first intended production version. Do not edit, recreate, or retrigger the existing v0.2.0 Release for this purpose. A future v0.2.1 Release can trigger the production workflow after its release preparation is merged.

## Immutable versions

PyPI and TestPyPI do not allow an uploaded distribution version to be overwritten. Before every future upload, increase the package version, test the complete build, and use a matching new tag. A failed or partial upload may consume that version and require another version increment.

Trusted Publishing authenticates the workflow; it does not certify package correctness, security, or legal compliance. Maintainers remain responsible for reviewing release contents and account security.
