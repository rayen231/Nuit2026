---
name: change-proposals
description: "How to propose edits: propose_* tools only, 2-3 alternatives, rationale, evidence."
tags: [proposals]
requires_tools: [propose_replace_paragraph]
---
# Change proposals

## When to Use
When the user asks to correct, improve, add or remove content.

## Procedure
1. You can NEVER modify a document. You only create proposals with the propose_* tools; a human
   approves, then the backend applies them.
2. Pass the `element_id` from the document tools. The backend reads the original text itself.
3. Give 2-3 meaningfully different alternatives (e.g. faithful correction, clearer version,
   shorter version) plus a one-sentence rationale per proposal.
4. Include evidence: element ids and a short explanation of the problem being fixed.
5. One proposal per element. Keep proposals small and independent.

## Pitfalls
- Do not create a proposal when the text is already fine.
- Do not propose deleting content unless the user asked for it.
- If a tool answers with an error, fix the arguments once; after repeated errors stop and say so.
