---
id: managed-agent-provision
title: Provision a managed agent
type: runbook
status: draft
sensitivity: public
summary: "Generic fail-closed procedure for authorizing, creating, and verifying a managed agent."
owner: automation-owner
created: 2026-07-16
updated: 2026-07-16
tags: [agents, provision, runbook]
parent: managed-agents-moc
---

# Provision a managed agent

## Preflight

Confirm human authorization, a unique kebab-case identity, a bounded purpose, least-privilege slash-terminated prefixes, sensitivity review, rollback authority, and an approved secure location for access material. Stop if any item is missing.

## Action

Add the committed scope row, create a roster note from the agent template, provision only the minimum approved access outside Git, and record non-secret evidence for each completed step.

## Verify

Prove the identity is listed once, allowed paths pass, an out-of-scope probe fails closed, the roster note validates, and no secret value entered Git.

## Rollback

Revoke newly granted access, remove the scope row and unverified roster entry, restore affected files from reviewed evidence, and document the non-sensitive reason for rollback.
