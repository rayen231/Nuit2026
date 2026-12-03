---
name: ocr-analysis
description: "Judge OCR output: confidence, unreadable parts, suspicious characters; flag for human verification."
tags: [ocr, visual]
---
# OCR analysis

1. `get_ocr_confidence` first: regions under the threshold are listed as `needs_human_check`.
2. Report each low-confidence or unreadable region as `finding_type="low_confidence"` with the OCR
   text as evidence and say it needs human verification. Never "fix" the text yourself.
3. Typical OCR errors: 0/O, 1/l/I, 5/S, missing accents, currency symbols dropped (€ -> a dot),
   merged/split words. Mention them as possibilities, not facts.
4. Numbers and dates are high-stakes: if an amount or date is low confidence, say so explicitly.
