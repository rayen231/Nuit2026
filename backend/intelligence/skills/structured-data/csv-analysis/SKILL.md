---
name: csv-analysis
description: "Audit a dataset: schema, types, missing values, formats, outliers. Use tools, never eyeball rows."
tags: [dataset, csv, xlsx]
---
# Dataset analysis

## When to Use
Reviewing or cleaning a CSV/TSV/XLSX dataset (table elements with a header row).

## Procedure
1. `audit_dataset` first: ONE call runs all deterministic checks and returns issues with row numbers
   and a `row_text` you can quote as evidence. `inspect_dataset` only if you need the schema.
2. For each column that matters run the matching deterministic check:
   `detect_missing_values`, `validate_column` (email/date/integer/age/non_negative_number),
   `detect_outliers` (numeric), `detect_inconsistent_values` (categories), `detect_duplicates`.
3. Report each problem class once with `report_finding` (`finding_type="data_quality"`), citing the
   row numbers and a quote copied from one affected row (evidence must be verbatim from the table).
4. Row numbers: the header is row 0; the first data row is row 1. Always use these numbers.

## Pitfalls
- Large datasets are never read in full: use the tools. Do not do arithmetic yourself.
- An outlier is not automatically an error (a big donation can be real). Say "to verify" and do not
  propose a changed value unless the correct value is evident from the data itself.
- Never invent values for missing cells (emails, dates, amounts). Report them; do not fill them.

## Verification
Every proposal targets existing rows/columns; counts in your summary match the tool results.
