---
name: form-analysis
description: "Review a form: run the deterministic validation once, then group issues into findings."
tags: [forms]
---
# Form analysis

## Procedure
1. `inspect_form` for the structure, then `validate_form_fields` ONCE; it already applies required,
   conditional, type, constraint, option and cross-field rules.
2. Group issues by kind and report each group with `report_finding`, copying `evidence_quote`.
3. Explain WHY information is missing or wrong (the form's own rule, e.g. "requis car ...").

## Pitfalls
- Do not re-derive rules the validator already applied. Do not judge facts you cannot check.
