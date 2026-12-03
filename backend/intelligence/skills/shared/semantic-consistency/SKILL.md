---
name: semantic-consistency
description: "Detect contradictions: dates, numbers, names, counts and statements that disagree across sections."
tags: [consistency]
---
# Semantic consistency

## Procedure
1. Extract the checkable facts per section: dates, amounts, counts (participants, items), names, totals.
2. Use `search_document` to find every mention of each fact; compare values.
3. Recompute totals with `sum_table_column`; compare with the stated total in the text AND the table.
4. A contradiction finding needs evidence from BOTH conflicting elements (verbatim quotes).
5. Differences that are explained in the text (a date of creation vs a date of registration) are not
   contradictions; mention the explanation if you doubt.

## Pitfalls
- Same number formatted differently (12 000 / 12000) is not a contradiction.
- Do not decide which value is right unless the document itself says so; report both.
