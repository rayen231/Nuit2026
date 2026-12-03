---
name: fact-preservation
description: "When rewriting text, keep every number, date, name and commitment unchanged."
tags: [rewriting, facts]
---
# Fact preservation

## When to Use
Before proposing any rewritten text (correction, simplification, restructuring).

## Procedure
1. List the facts in the original: numbers, amounts, dates, names, places, obligations.
2. Rewrite for clarity only. Every listed fact must appear in each alternative, same value.
3. Never add facts, estimates or examples that are not in the source.
4. If a fact looks wrong, do not silently fix it: keep it and raise a separate finding.

## Pitfalls
- Rounding ("12 000" -> "environ 12 000") changes meaning; keep the exact figure.
- Translating or reformatting dates is fine only if the date stays the same.

## Verification
The backend runs a deterministic check that flags missing or new numbers/dates/names; aim for a clean pass.
