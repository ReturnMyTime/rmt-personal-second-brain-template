---
id: meta-moc
title: Meta and governance
type: moc
status: draft
sensitivity: public
summary: "Map of content rules, authoring conventions, retrieval guidance, and repository governance."
owner: knowledge-owner
created: 2026-07-16
updated: 2026-07-16
tags: [governance, meta]
---

# Meta and governance

Template state: no active personal content is stored here.

## What belongs here

Repository-wide policies, controlled vocabularies, templates, and instructions for validating or retrieving Markdown knowledge.

## What does not belong here

Personal facts, operational evidence, credentials, private identifiers, and domain-specific records.

## Git and secure vault boundary

Git stores Markdown policy and non-secret vault pointers. A secure vault stores credentials, raw sensitive material, and secret values; Git records only the minimum locator and handling context needed to find an authorized item.

## Add the first evidence-backed note

Choose the relevant policy topic, start from a template, cite a durable source, assign a unique ID, and run the note and graph validators before commit.

## Governance map

- [[taxonomy-policy|Taxonomy]] defines where knowledge belongs.
- [[authoring-conventions|Conventions]] defines how notes are written and maintained.
- [[sensitivity-policy|Sensitivity policy]] defines repository and vault boundaries.
- [[mcp-retrieval-policy|Retrieval policy]] defines local discovery.
- [[agent-scope-policy|Agent scopes]] defines managed-agent write boundaries.
- [[brain-glossary|Glossary]] fixes shared vocabulary.
- [[templates-moc|Templates]] provides content-neutral starting points.
