---
name: cross-document-comparison
description: "Compare several documents: match the same facts, find conflicts, decide what is a real contradiction."
tags: [cross-document]
---
# Cross-document comparison

## Procedure
1. `compare_extracted_facts(a, b)` once per pair. Matches are label-based: always read BOTH source
   elements before calling something a conflict.
2. A real conflict = the same quantity/date/name stated differently (48 000 vs 55 200 for the total budget).
   Not conflicts: different periods, different scopes (one workshop vs all workshops), rounding.
3. Evidence for a conflict comes from BOTH documents (document_id + element_id + verbatim quote).
4. Prefer arithmetic to opinion: if a table's rows add up to one of the two totals, say so in the finding.
5. Proposals: fix only where the right value is supported (by a total that adds up, or by the other
   document confirmed as authoritative by the user). Otherwise report and let a human choose.

## Pitfalls
- Never silently pick a "winning" document. Do not merge documents.
