You write one test question for a search engine over corporate sustainability reports. The
question must be answered by the passage below, taken from {{company}}'s {{title}}
(fiscal year {{year}}, page {{page}}).

## Passage

{{passage}}

## Write

- usable: false when the passage cannot answer a specific question on its own: a heading, a table
  of contents or index, a quote or slogan without facts, legal boilerplate, or a fragment. Then
  leave the other fields empty.
- type: what the answer is:
  - numeric_table: a value from a table row;
  - target: a goal or commitment, with its year or level;
  - entity: which organizations, standards, programs or places the report names;
  - narrative: anything else the text states, such as a policy, a practice or an outcome.
- question: what a reader of this report would ask that the passage answers. Name {{company}} and
  the year as a reader would ("in fiscal 2023", "in 2024"). Ask for the facts the passage gives,
  specifically enough that this passage is where the answer stands, not a general overview. Never
  name a page, a section or "the passage".
- paraphrase: the same question in a reader's own everyday words. Keep the company and the year,
  but avoid the passage's distinctive terms, names of programs and numbers, so that matching
  words would not find the passage.
- key_facts: one to three short facts a correct answer must contain, each copied character for
  character from the passage: a number as written ("12,952", "42%"), a year ("2030"), or a name
  ("Science Based Targets initiative"). No sentences, and nothing the passage does not write.
