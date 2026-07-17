---
id: agent-scope-policy
title: Managed-agent scope policy
type: policy
status: draft
sensitivity: public
summary: "Defines committed path-prefix authorization for managed-agent staged changes."
owner: knowledge-owner
created: 2026-07-16
updated: 2026-07-16
tags: [agents, governance, scope]
parent: meta-moc
---

# Managed-agent scope policy

Managed agents use identities shaped `agent:<kebab-id>`. Each active row maps one identity to one or more comma-separated repository-relative path prefixes. Prefixes end with `/`; wildcards, absolute paths, dot segments, traversal, and backslashes are invalid.

Authorization is evaluated from the committed `HEAD` version of this file. A staged edit cannot widen its own permission. Rename and copy operations check both source and destination. An unlisted or malformed managed-agent identity fails closed. Human-operated identities that do not begin with `agent:` are outside this machine policy and remain subject to normal repository governance.

The v1 template has no active managed-agent rows.

<!-- agent-scopes:v1:start -->
```agent-scopes-v1
identity|allowed-prefixes
```
<!-- agent-scopes:v1:end -->
