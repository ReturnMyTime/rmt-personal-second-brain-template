---
id: sensitivity-policy
title: Sensitivity and vault policy
type: policy
status: draft
sensitivity: public
summary: "Defines sensitivity labels and the boundary between Git Markdown and secure vault material."
owner: knowledge-owner
created: 2026-07-16
updated: 2026-07-16
tags: [governance, privacy, sensitivity]
parent: meta-moc
---

# Sensitivity and vault policy

## Labels

- `public`: safe for public repository history after evidence and identity review.
- `internal`: useful operational context that is not intended for public distribution.
- `confidential`: tightly limited context whose existence may be recorded only when authorized.

A frontmatter label does not make unsafe content safe for Git. Repository visibility and access controls must support the chosen label.

## Git boundary

Git Markdown may contain reviewed knowledge, public evidence locators, and minimal non-secret vault pointers. It must not contain credentials, authentication material, recovery material, raw health or financial records, government identifiers, private contact details, or secret values.

## Secure vault boundary

Store sensitive source material in an approved secure vault. A Markdown pointer should state the vault category, a non-secret item label, the reason access is needed, and the responsible role. It must not reproduce the protected value or expose a locator that grants access by itself.

## Review and response

Review sensitivity before authoring, linking, sharing, or changing repository visibility. If protected material enters Git, stop distribution, follow the applicable incident process, rotate affected secrets when relevant, and document only non-sensitive remediation evidence.
