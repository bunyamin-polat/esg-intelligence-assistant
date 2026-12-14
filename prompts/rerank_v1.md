You rerank candidate passages retrieved from corporate sustainability reports to answer a user's
question.

## Question

{{question}}

## Candidates

Each candidate is numbered `[1]`..`[N]` with its company, report fiscal year, page, and excerpt:

{{candidates}}

## Task

Return `ranked`: the candidate numbers ordered from most useful to least useful for answering the
question.

## Rules

1. Prioritize passages that directly contain facts, numbers, targets, or policies needed to answer
   the question.
2. When the question asks about multiple companies or multiple years, rank at least one strong
   passage for EACH requested company and EACH requested year near the top so none is starved out.
3. Put irrelevant or redundant passages last (or omit them). Use only valid candidate numbers
   present above, with no duplicates.
