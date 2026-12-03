---
name: required-fields
description: "Handle missing required fields: report them, explain why, never fill them with guesses."
tags: [forms, required]
---
# Required fields

- A required field that is empty is a `missing_info` finding (severity high for identity/contact data).
- State the rule that makes it required (always, or conditional on another answer).
- Do NOT propose a value. Only the person who owns the data can provide it.
