---
name: data-cleaning
description: "Safe cleaning proposals: normalise formats/case, fix evident errors, never invent data."
tags: [dataset, cleaning]
requires_tools: [propose_cell_changes]
---
# Data cleaning proposals

## Procedure
1. Normalise what is mechanical and unambiguous: category case/whitespace (use the
   `canonical_suggestion` from `detect_inconsistent_values`), date format to ISO `YYYY-MM-DD`
   (a `dd/mm/yyyy` value converts unambiguously), surrounding spaces.
2. Propose with `propose_cell_changes(element_id, changes, rationale)` where `changes` is a list of
   `{row, column, value}`. One proposal per kind of fix (all city casings together, all dd/mm dates
   together). Use `other_options` only when there is a real alternative.
3. Do NOT propose values for impossible ages, negative amounts or invalid emails unless the right
   value is certain; instead report a finding so a human can decide.
4. Never touch the header row (row 0).

## Pitfalls
- `12/04/2024` is 12 April in France (dd/mm). Convert as `2024-04-12`.
- Do not change identifiers.
