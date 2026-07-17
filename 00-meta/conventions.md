---
id: authoring-conventions
title: Authoring conventions
type: policy
status: draft
sensitivity: public
summary: "Defines evidence-first authoring, frontmatter, linking, review, and lifecycle practices."
owner: knowledge-owner
created: 2026-07-16
updated: 2026-07-16
tags: [authoring, governance]
parent: meta-moc
---

# Authoring conventions

## Evidence-first authoring

Write only what a cited source or direct observation supports. Separate observation from inference and label uncertainty. Prefer one maintainable note over duplicated prose. Never add credentials, raw private identifiers, or secret values.

## Required structure

Every governed Markdown file begins with complete frontmatter accepted by the repository schema. Summaries describe that file specifically and stay within the schema limit. Owners and tags use lowercase kebab-case. Nested notes name one resolvable parent. Links use note IDs, not filesystem guesses.

## Sources and changes

Use `source` for a durable, non-secret locator when appropriate. Use `sha256` only when content integrity must be pinned. Update `updated` when meaning changes. A correction should preserve evidence context and explain consequential changes in the body.

## Lifecycle

- `draft`: incomplete or awaiting evidence review.
- `active`: current working knowledge with sufficient support.
- `authoritative`: reviewed reference intended to govern work.
- `archived`: retained for provenance but no longer current.

Move a note forward only after its claims, links, sensitivity, and owner are reviewed. Archive rather than erase material needed for provenance; remove content only under the applicable retention or privacy policy.

## Validation workflow

Before commit, validate frontmatter, graph edges, template mode, sensitivity placement, and managed-agent scope. Resolve errors at their source; do not weaken a policy to make a change pass.
