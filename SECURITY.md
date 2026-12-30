# Security policy — support-agent-core

## Reporting a vulnerability

Do not open a public issue. Report privately through GitHub's "Report a vulnerability" (private security advisory)
on this repository, or contact the repository owner directly. Include steps to reproduce, the affected version and
the impact. Do not include real customer data or live credentials in the report.

## Threats

[docs/threats.md](docs/threats.md) lists what can happen, what protects against it and which test proves it.

## Zero-PII policy

Logs, traces, audit records and issues carry identifiers only — never ticket text, e-mail addresses, names, tokens or
secrets. Test data is synthetic.

## Secrets

Secrets come only from environment variables or a secret store, never from committed files. If a secret is committed:
revoke and rotate it first, then remove it from the repository, then record the incident.

## Public repository hygiene

This repository must never contain brand-specific data, customer names, internal
portal or pipeline IDs, internal prompts, PHP/GPL code or closed-source code. In CI,
`scripts/check_repo_boundaries.py` blocks PHP files, adapter code and imports of closed packages in the core, and the inline secret-scan
allow marker outside `tests/`; gitleaks blocks secrets. The names of private products are not listed here, so CI cannot
look for them: the maintainers' own check does that before a publication. Internal prompts and customer names are not
detected automatically and are checked in review.

Reports are read by the maintainer. This is a free project without a guarantee, so no response or fix time is promised.
