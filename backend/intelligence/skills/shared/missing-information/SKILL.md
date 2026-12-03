---
name: missing-information
description: "Find missing sections/information; distinguish mandatory, optional, unknown and unavailable."
tags: [completeness]
---
# Missing information

## Procedure
1. Compare the outline with what this kind of document normally contains (rapport d'activité:
   introduction, actions, bilan/budget, calendrier, risques, conclusion/perspectives; compte rendu:
   participants, ordre du jour, décisions, actions/échéances).
2. Classify each gap: mandatory (document is misleading/unusable without it), optional (useful),
   unknown (cannot tell), unavailable (the document says it is not available).
3. Report mandatory gaps as `finding_type="missing_info"` (evidence: the closest existing element,
   e.g. the heading list or the section that should reference it).
4. You may propose a new section with `propose_insert_section` containing only a neutral skeleton or
   placeholders such as "À compléter"; NEVER invent content, numbers or facts.

## Pitfalls
- Do not demand sections the document type does not need.
