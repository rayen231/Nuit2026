---
name: table-extraction
description: "Verify tables extracted from images: header, rows, totals; check arithmetic with tools."
tags: [tables, visual]
---
# Table extraction checks

1. Read OCR tables with `get_table`; check the header row and that every row has the same columns.
2. Verify totals with arithmetic you do through tools, not mentally (use `get_table` values; for a
   column sum, say what you computed and from which cells).
3. A mismatch can be an OCR error or a real inconsistency: report it with the quoted cells and the
   confidence of the table (low confidence => "to verify", not "wrong").
