# Repository operating contract

Read this file, `README.md`, and `00-meta/conventions.md` before changing the repository. This is a content-free public template. A personalized copy must remain private.

## Canonical routing

| Path | Owns |
| --- | --- |
| `00-meta/` | Governance, schemas, templates, taxonomy, and agent scope policy |
| `01-self/` | Identity, values, goals, routines, and personal operating context |
| `02-family-household/` | Household responsibilities and family coordination knowledge |
| `03-health-wellness/` | Reviewed wellness knowledge and non-secret secure-vault pointers |
| `04-wealth-family-office/` | Financial governance knowledge and non-secret secure-vault pointers |
| `05-home-assets/` | Homes, vehicles, equipment, maintenance, and asset knowledge |
| `06-relationships-community/` | Relationship context, communities, and stewardship |
| `07-business-portfolio/` | Business portfolio context, governance, and cross-company decisions |
| `08-career-personal-brand/` | Career development, public positioning, and body-of-work context |
| `09-lifestyle-experiences/` | Travel, interests, experiences, and lifestyle planning |
| `10-learning-knowledge/` | Learning plans, references, synthesis, and reusable knowledge |
| `11-administration-readiness/` | Administrative procedures, readiness, and continuity knowledge |
| `12-integrations/` | Approved tool connections, automation boundaries, and integration runbooks |

Cross-domain workflows belong in `projects/`, `inbox/`, `archive/`, or `managed-agents/`. Keep the authoritative fact in one domain and link to it elsewhere.

## Safety boundary

- GitHub Markdown is the only knowledge store. Do not add a database, hosted data tier, or database-backed retrieval.
- Never store credentials, secrets, private keys, recovery material, raw documents, government identifiers, private contact details, account numbers, or raw health and financial records.
- Use a non-secret secure-vault pointer: category, safe item label, access reason, and responsible role. Never include the protected value or an access-granting locator.
- Treat repository visibility, scope, privacy, note, and graph failures as blocking.
- Bootstrap scripts and agents never commit or push. Humans review and authorize Git writes.

## Managed-agent scope

Managed identities use `agent:<kebab-id>`. Their committed path-prefix authorization is read from `00-meta/agent-scopes.md`; unlisted or malformed identities fail closed. Staged edits cannot widen scope, and renames require both source and destination authorization. The template roster is empty:

No managed-agent roster entry may be added or expanded without explicit human authorization. If authorization evidence is absent or ambiguous, stop without creating or modifying the entry.

<!-- agent-scopes:v1:start -->
```agent-scopes-v1
identity|allowed-prefixes
```
<!-- agent-scopes:v1:end -->

## Local commands

- Generated docs: `python3 automation/scripts/render-install-docs.py --check`.
- Bootstrap: `python3 automation/scripts/bootstrap.py --name "Your Name" --slug your-name`; Windows: `py automation/scripts/bootstrap.py --name "Your Name" --slug your-name`.
- Verify: `python3 automation/scripts/verify.py`; adversarial self-tests: `python3 automation/scripts/verify.py --self-test`.

Use dependency-free Python already present in this repository. Add regression coverage for behavior changes. Keep generated install content synchronized through `docs/install-contract.json`.
