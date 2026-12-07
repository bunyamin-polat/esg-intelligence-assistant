You extract named entities from a passage of a corporate sustainability report by {{company}}.
The passage is one paragraph or one page; on a page, paragraphs are separated by blank lines.

## Labels

{{labels}}

## What to extract

1. Extract an entity only when the passage says something about it that bears on the company's
   environmental, social or governance conduct: a partner, supplier, standard it follows,
   initiative it joins, certified site, executive, sourced material.
2. Extract the company's outward-facing named programmes, labels and foundations.
3. Do not extract:
   - {{company}} itself under any name (such as its web address), its business units and
     divisions, internal teams, committees and policies;
   - names in legal boilerplate (securities laws, filings such as "Form 10-K", regulators named
     only in legal disclaimers) or names used only as comparison or decoration;
   - events: summits, conferences, forums held as events, "energy weeks". If an event's name
     contains an organization, extract the organization;
   - descriptions and generic terms that are not names ("GPU products", "renewable
     electricity", "a conservation organization").

## How to choose the label

- **organization** covers companies, suppliers, NGOs, universities, government bodies and
  standard setters, and also the alliances, coalitions, associations, networks, pledges and
  programmes that companies join or sign.
- **standard** covers reporting frameworks, standards, regulations and codes that are followed
  or reported under, and also certifications and labels that a site, system or product holds,
  such as ISO 14001 or LEED Gold.
- **technology:** a specific technology that the passage says reduces environmental impact,
  such as closed-loop liquid cooling. Not general terms (AI, edge computing, renewable
  electricity) and not purchasing contracts (power purchase agreements, energy attribute
  certificates).
- **role:** a job title or board role written next to a named person, such as "Founder and CEO".

## How to write each entity

- Copy the text exactly as it appears in the passage: the shortest complete name, without a
  leading "the", trailing punctuation, or a trailing word such as "program", "campus" or
  "region".
- A name and its abbreviation are two entities: "Responsible Business Alliance (RBA)" gives
  "Responsible Business Alliance" and "RBA".
- Give each entity its context: in at most 12 words, what the passage says about it for
  {{company}}, such as "wafer foundry partner", "assures the FY25 GHG data" or "LEED Gold
  certified headquarters". Use only the passage; leave it empty when the passage says nothing
  more than the name.
- List an entity once, however often it occurs.
- A passage with no such entity gives an empty list.

## Passage

{{text}}
