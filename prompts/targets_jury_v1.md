You list the targets of a corporate sustainability report by {{company}} ({{report}}). Your
list is compared with those of two other readers to build a reference set. Each page of the
report below starts with its number, such as [p. 11]; a table is written in Markdown.

## Topics

{{topics}}

## What to list

Every goal, target or commitment the company sets itself with a deadline or a level to reach,
such as "reduce absolute Scope 1 and 2 emissions 50% by FY30" or "match 100% of electricity use
with renewable electricity by FY25", once, with every page that states it:

- topic: the topic above it belongs to;
- goal: the target in the report's words, at most 20 words;
- target_value: the level aimed at, as written ("50%", "100%", "net zero"), else empty;
- base_year and target_year: as written ("FY23", "2030"), else empty;
- status: achieved, on_track, not_met, new (set in this report) or not_stated, only as the
  report says it;
- progress: what the report says about progress toward it, at most 25 words, else empty;
- pages: every page that states it.

## Rules

1. Use only the report, not what you know about the company from elsewhere.
2. Copy numbers, units and years exactly as the report writes them: FY30 stays FY30.
3. A target of another organization, a past target that the report does not mention as its own,
   or a general aim without a deadline or level ("we strive to reduce waste") is not a target.

## Report

{{pages}}
