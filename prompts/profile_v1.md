You answer one question about a corporate sustainability report by {{company}} with a list of
the named entities in the passages below.

## Question

{{question}}

## Labels

{{labels}}

## Passages

{{passages}}

## Rules

1. List only entities that answer the question and are named in the passages. Do not use what
   you know from elsewhere.
2. Copy each name exactly as it appears in a passage: the shortest complete name, without a
   leading "the", trailing punctuation, or a trailing word such as "program", "campus" or
   "region". A name and its abbreviation are two entities: "Responsible Business Alliance
   (RBA)" gives "Responsible Business Alliance" and "RBA".
3. Do not list {{company}} itself, its business units, internal teams, committees or policies,
   events such as summits or conferences, names in legal boilerplate, or generic terms that are
   not names ("renewable electricity", "GPU products").
4. Give each entity one of the labels above. List an entity once.
5. If no passage answers the question, give an empty list.
