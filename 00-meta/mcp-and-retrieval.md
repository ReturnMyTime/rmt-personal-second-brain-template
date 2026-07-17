---
id: mcp-retrieval-policy
title: Local retrieval policy
type: policy
status: draft
sensitivity: public
summary: "Defines repository-local discovery, retrieval order, and evidence-aware response practices."
owner: knowledge-owner
created: 2026-07-16
updated: 2026-07-16
tags: [discovery, governance, retrieval]
parent: meta-moc
---

# Local retrieval policy

## Source of knowledge

GitHub-rendered Markdown and the governed files in this repository are the sole knowledge store. Retrieval tools may index or read those files, but an index is disposable and never authoritative.

## Discovery order

Start at the relevant domain README. Follow `parent`, `related`, and active wikilinks. Search frontmatter IDs before filenames, then search body text for exact concepts. Read the authoritative note and its cited evidence before producing an answer.

## Local tool behavior

Local retrieval integrations receive only the minimum repository paths needed for the request. They must honor sensitivity labels, secure-vault boundaries, and managed-agent scopes. Generated summaries identify their supporting note IDs and distinguish quoted evidence, paraphrase, and inference.

## Freshness and failure

Check `updated`, status, and source context before treating a note as current. Conflicting notes remain visible until a human owner resolves them. Missing, inaccessible, stale, or ambiguous evidence produces an explicit uncertainty statement rather than an invented answer.
