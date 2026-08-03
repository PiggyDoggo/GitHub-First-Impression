# Responsible Use

GitHub First Impression is intended for ordinary, user-initiated review of the visible documentation and maintenance signals of one public GitHub repository. Appropriate uses include reviewing your own open-source project, preparing constructive feedback for a project you participate in, and learning what documentation signals help new visitors.

## Access boundaries

The tool supports public repositories only and communicates exclusively with GitHub's official REST API at `https://api.github.com`. It does not access or parse GitHub HTML pages. There is deliberately no HTML fallback: an API failure, access denial, or exhausted quota must remain authoritative, and page parsing would be brittle and could violate user expectations or platform rules.

The tool does not bypass authentication, authorization, CAPTCHA, or other controls. It does not rotate tokens, IP addresses, proxies, or User-Agent values. It stops when GitHub reports a rate limit instead of retrying in the background. These limits protect GitHub's service and its users and must not be treated as obstacles to evade.

There is no bulk mode, repository discovery, or GitHub Search API integration. Each run analyzes only the public repository URL explicitly supplied by the user. Bulk scanning is intentionally excluded because it would increase platform load and create collection and profiling risks.

## Token safety

A GitHub token is optional. Prefer setting it temporarily through `GITHUB_TOKEN`; passing `--token` can expose it in shell history or process listings. Use a narrowly scoped token that needs no permissions beyond reading public repository information. The program places the value only in the HTTPS `Authorization` header. It does not save, print, cache, rotate, request, or embed the token in URLs or reports. Remove the environment variable when it is no longer needed:

```bash
unset GITHUB_TOKEN
```

Never commit a token, place it in project files, or share a generated shell history containing one. Revoke a token promptly if it may have been exposed.

## Content rights and privacy

Public availability does not remove copyright or license restrictions. Repository source code, README text, images, and documentation remain governed by the original repository's license and applicable copyright law. This tool reports short facts and rule results; it does not reproduce complete README files or source code. Review the repository license before copying, modifying, or redistributing its content.

Do not use this project for privacy collection, contributor profiling, harassment, surveillance, discrimination, or unlawful activity. It does not collect contributor email addresses or build profiles, and users must not modify it for those purposes.

## Your responsibility

Users are responsible for following GitHub's Terms of Service, API policies, repository licenses, copyright requirements, privacy obligations, and applicable local law. This document and project are not legal advice, and they cannot guarantee that a particular use is lawful in every country or context. Consult a qualified professional when legal certainty is required.
