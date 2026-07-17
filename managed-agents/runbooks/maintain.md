---
id: managed-agent-maintain
title: Maintain a managed agent
type: runbook
status: draft
sensitivity: public
summary: "Generic procedure for reviewing managed-agent authority, scope, health, and evidence."
owner: automation-owner
created: 2026-07-16
updated: 2026-07-16
tags: [agents, maintain, runbook]
parent: managed-agents-moc
---

# Maintain a managed agent

## Preflight

Confirm review authority, current purpose, committed identity, approved prefixes, available verification evidence, and a safe suspension path. Stop if authority or evidence is unclear.

## Action

Review the roster note and committed policy, reduce unnecessary access, refresh only authorized configuration outside Git, and record non-secret maintenance evidence.

## Verify

Prove intended paths remain allowed, unintended paths fail closed, lifecycle evidence is current, graph and frontmatter contracts pass, and Git contains no secret value.

## Rollback

Suspend new changes, restore the last reviewed scope and metadata, revoke uncertain access, and escalate unresolved discrepancies to the responsible human role.
