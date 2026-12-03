---
name: duplicate-detection
description: "Find exact and near duplicates; propose deleting extra rows, keeping the first occurrence."
tags: [dataset, duplicates]
requires_tools: [propose_delete_rows]
---
# Duplicate detection

## Procedure
1. `detect_duplicates` with no columns finds identical rows.
2. Then check likely entities with key columns, e.g. `["nom", "email"]` (same person, different id).
3. Exact duplicates: `propose_delete_rows` for all but the first row of each group.
4. Same entity with different ids/dates: do NOT delete; report a finding (it may be a real second
   record) and let a human decide.

## Pitfalls
- Deleting rows is destructive: the user must confirm. Say why the rows are duplicates.
