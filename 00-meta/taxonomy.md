---
id: taxonomy-policy
title: Knowledge taxonomy
type: policy
status: draft
sensitivity: public
summary: "Defines domain placement, note classes, identifiers, and cross-domain linking rules."
owner: knowledge-owner
created: 2026-07-16
updated: 2026-07-16
tags: [governance, taxonomy]
parent: meta-moc
---

# Knowledge taxonomy

## Domain placement

Numbered directories are durable areas of responsibility. Place a fact in the domain responsible for maintaining it, then link related domains rather than duplicating the fact. `00-meta` owns governance; `01` through `12` own personal knowledge categories. `projects`, `inbox`, `archive`, and `managed-agents` provide cross-domain workflows.

## Note classes

- A MOC is a map and entry point, not a fact store.
- A note records one evidence-backed subject or claim set.
- An entity note describes a durable subject without inventing attributes.
- A decision records context, options, evidence, outcome, and review conditions.
- A project note records a bounded outcome, evidence, next action, and completion rule.
- An agent note records an approved managed-agent identity, scope, lifecycle state, and evidence.
- A runbook records repeatable preflight, action, verification, and rollback steps.

## Identifiers and placement

Every governed note has one globally unique lowercase kebab-case `id`. Filenames should be descriptive lowercase kebab-case. A nested note has one resolvable `parent`; `related` holds optional peer IDs. Root and one-level README MOCs may omit `parent`.

## Cross-domain knowledge

Keep the authoritative note in one domain. Other domains use `related` edges or active wikilinks. A link supplements evidence; it does not replace source context or permission checks.
