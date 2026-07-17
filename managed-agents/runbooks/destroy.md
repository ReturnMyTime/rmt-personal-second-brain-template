---
id: managed-agent-destroy
title: Destroy a managed agent
type: runbook
status: draft
sensitivity: public
summary: "Generic procedure for revoking a managed agent and retaining safe destruction evidence."
owner: automation-owner
created: 2026-07-16
updated: 2026-07-16
tags: [agents, destroy, runbook]
parent: managed-agents-moc
---

# Destroy a managed agent

## Preflight

Confirm destruction authority, the exact managed identity, dependencies, retention requirements, access inventory, and recovery boundaries. Stop if another approved process still depends on the identity.

## Action

Disable execution, revoke access outside Git, remove the committed scope row, archive or remove the roster note according to retention policy, and capture non-secret evidence.

## Verify

Prove the identity can no longer act, no active scope row remains, dependent processes have an authorized path forward, and retained evidence contains no secret value.

## Rollback

If destruction was unauthorized or incomplete, keep the identity disabled, restore only reviewed metadata, escalate to the responsible human role, and require a fresh provision procedure before access returns.
