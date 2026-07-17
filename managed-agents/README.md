---
id: managed-agents-moc
title: Managed agents
type: moc
status: draft
sensitivity: public
summary: "Routes approved managed-agent records, lifecycle evidence, scope policy, and generic runbooks."
owner: automation-owner
created: 2026-07-16
updated: 2026-07-16
tags: [agents, automation]
---

# Managed agents

Template state: no active personal content is stored here.

## What belongs here

Approved managed-agent records, non-secret lifecycle evidence, scope references, and generic provision, maintenance, and destruction procedures.

## What does not belong here

Credentials, access material, unapproved agent identities, private payloads, or claims that provisioning occurred without verification evidence.

## Git and secure vault boundary

Git holds agent metadata, committed scope, runbooks, and non-secret proof. Authentication and protected operational material stay in a secure vault.

## Add the first evidence-backed note

Obtain approval, define a kebab-case agent identity and least-privilege prefixes, capture non-secret evidence, and parent the roster note to `managed-agents-moc`.

The template roster is empty. `.gitkeep` preserves its directory without creating an active agent.
