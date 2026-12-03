---
name: field-completion
description: "When a field may be corrected or filled: only from evident normalisation or other fields."
tags: [forms, proposals]
requires_tools: [propose_field_changes]
---
# Field completion rules

ALLOWED
- Normalise a malformed value whose intent is evident: `12/04/2024` -> `2024-04-12`, `06 12 34 56 7`
  fix only if complete, trim spaces, fix an obvious typo in an e-mail domain you can see elsewhere.
- Fill an empty field from other fields of the SAME form (give them in `derived_from`), e.g. a
  "nom complet" from "nom" and "prénom".

FORBIDDEN
- Inventing any personal or factual information (names, e-mails, addresses, dates, amounts).
- Guessing a value because a rule requires one.
The backend rejects any fill of an empty field that lacks a non-empty `derived_from` source.
