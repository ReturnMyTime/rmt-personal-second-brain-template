---
id: repository-readme
title: Personal second brain template
type: moc
status: draft
sensitivity: public
summary: "Installs a content-free, GitHub-only personal knowledge system for a person and their AI agents."
owner: knowledge-owner
created: 2026-07-16
updated: 2026-07-17
tags: [installation, personal-knowledge, template]
---

<!-- install:v1:start -->
# Build a private second brain your AI can actually operate.

## Agent-first setup

Copy this prompt into your AI coding agent after cloning your private repository:

```text
Set up this repository as my private personal second brain.
Read README.md and AGENTS.md, confirm GitHub CLI is installed, run gh auth status, and use gh auth login if authentication is required.
Confirm the GitHub repository is private, run the bootstrap command with my name and slug, then run verification.
If my preferred name or slug is missing, ask for only my preferred name and slug before running bootstrap.
Do not add private facts, credentials, raw records, commit, or push. Stop and explain any failed safety gate.
```

### Four steps

1. **Create a private repository**
   Choose Use this template on GitHub and create a new private repository.

2. **Clone your repository**
   Clone the new private repository, then open its root directory in your AI coding agent.

3. **Let your agent bootstrap the brain**
   Give the copy-ready prompt above to the agent. Provide your preferred name and slug when it asks.

4. **Verify before adding knowledge**
   Run the verification command and require the documented success line before adding knowledge.

### GitHub CLI prerequisite

Install GitHub CLI (`gh`). Authenticate to GitHub, then confirm the active account:

```sh
gh auth login
gh auth status
```

[Use this template](https://github.com/ReturnMyTime/rmt-personal-second-brain-template/generate) and create the new repository as private.

### Bootstrap commands

macOS or Linux:

```sh
python3 automation/scripts/bootstrap.py --name "Your Name" --slug your-name
```

Windows PowerShell:

```powershell
py automation/scripts/bootstrap.py --name "Your Name" --slug your-name
```

Then verify:

```sh
python3 automation/scripts/verify.py
```

Expected result: `OK: personalized private brain passes all verification gates.`

Want guided practice? [Join AI Operators Academy](https://www.skool.com/aioperatoracademy?utm_source=github&utm_medium=template&utm_campaign=personal-second-brain).
<!-- install:v1:end -->

## What you get

This MIT-licensed template provides 13 governed knowledge domains, reusable note templates, private-data gates, relationship validation, and managed-agent boundaries. Git Markdown is the only knowledge store. A GitHub account and private repository are required; no additional database or hosted-retrieval vendor is required.

`__PERSON_NAME__` is an installation placeholder. Bootstrap replaces it with the name you provide; it does not create personal facts.

## Privacy boundary

Create the personalized repository as **private**. Keep reviewed knowledge and non-secret secure-vault pointers in Git. Keep credentials, private keys, recovery material, government identifiers, private contact details, account numbers, raw health or financial records, signed documents, and secret values out of Git history.

Bootstrap and verification operate locally. They never commit or push. Review the resulting diff before you decide whether to commit it.

## Manual fallback

If you are not using an AI coding agent, install GitHub CLI, run `gh auth login`, and confirm the active account with `gh auth status`. Create and clone a private repository from this template. From the repository root, run the macOS/Linux or Windows bootstrap command shown above, then run verification. Use only a display name and lowercase kebab-case slug; bootstrap does not ask for private facts.

## Architecture

- `00-meta/`: governance, schema, templates, and scope policy.
- `01-self/` through `12-integrations/`: durable personal knowledge domains.
- `projects/`, `inbox/`, and `archive/`: cross-domain lifecycle paths.
- `managed-agents/`: empty-by-default agent roster and lifecycle runbooks.
- `automation/`: dependency-free local safety and verification code.

Start with an evidence-backed note from `00-meta/_templates/`. Store one authoritative fact once, then connect domains with governed links.

## Troubleshooting

- Repository not private: stop and change visibility before personalization.
- Python command not found on Windows: use `py` instead of `python3`.
- Bootstrap refuses the slug: use lowercase letters and numbers separated by single hyphens.
- Verification fails: read the reported gate, correct the local file, and rerun. Do not bypass privacy or scope failures.
- Install docs drift: run `python3 automation/scripts/render-install-docs.py`, then rerun its `--check` mode.

## Verification and CI

Run the same full, read-only gate used in CI:

```sh
python3 automation/scripts/verify.py
```

Run isolated adversarial plants for the privacy, graph, managed-agent scope,
private-remote, and transactional rollback boundaries:

```sh
python3 automation/scripts/verify.py --self-test
```

Windows PowerShell users can replace `python3` with `py`. GitHub Actions runs
the unit suite and full gate on Ubuntu, macOS, and Windows with complete Git
history. The Windows job also executes native handle-pinned traversal,
transactional replacement, and the PowerShell bootstrap launcher. CI requires
no repository secrets.

## Learn to operate AI systems

Want guided implementation, operating patterns, and a community of practitioners? [Join AI Operators Academy](https://www.skool.com/aioperatoracademy?utm_source=github&utm_medium=template&utm_campaign=personal-second-brain).
