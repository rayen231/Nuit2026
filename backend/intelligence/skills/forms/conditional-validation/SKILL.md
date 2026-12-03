---
name: conditional-validation
description: "Conditional requirements and cross-field consistency (e.g. age vs birth date, end before start)."
tags: [forms, consistency]
---
# Conditional validation

- `required_if` makes a field mandatory depending on another answer (e.g. enfants = oui => nombre).
- Cross-field checks: declared age vs birth date, end date before start date, totals vs components.
- Report an inconsistency with BOTH fields as evidence; do not choose which one is right unless one of
  them is evidently malformed.
