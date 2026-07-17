---
id: automation-moc
title: Local automation
type: moc
status: draft
sensitivity: public
summary: "Documents dependency-free generation, verification, and bootstrap commands for the repository."
owner: automation-owner
created: 2026-07-16
updated: 2026-07-17
tags: [automation, verification]
parent: meta-moc
---

# Local automation

Automation is dependency-free Python. It operates on local repository files and Git metadata. It does not commit, push, upload knowledge, or create a hosted data layer.

## Bootstrap prerequisite

Install GitHub CLI (`gh`) before bootstrap. Authenticate to GitHub and confirm the active account:

```sh
gh auth login
gh auth status
```

Bootstrap stops if GitHub CLI is unavailable, authentication is inactive, or the `origin` repository cannot be proven private. It prints a stable failure category without including command output or private exception details.

## Generate deterministic artifacts

Run after governed note metadata or the installation contract changes:

- macOS or Linux: `python3 automation/scripts/generate.py`
- Windows PowerShell: `py automation/scripts/generate.py`
- Make: `make generate`

Generation validates every governed note first. It then updates `llms.txt` and the marked installation sections in `README.md` and `docs/index.html`. A second run makes no changes.

## Verify without mutation

Run before review or commit:

- macOS or Linux: `python3 automation/scripts/verify.py`
- Windows PowerShell: `py automation/scripts/verify.py`
- Make: `make verify`

Verification checks frontmatter, graph integrity, private-data boundaries, template or personalized identity, agent scopes, generated files, installation guidance, the Pages site, and repository nonmutation. It does not regenerate files.

## Run the self-test suite

- macOS or Linux: `python3 -m unittest discover -s automation/tests -v`
- Windows PowerShell: `py -m unittest discover -s automation/tests -v`
- Make: `make selftest`

Keep personal facts out of the public template. Keep secrets, credentials, private identifiers, and raw sensitive records out of every Git repository.
