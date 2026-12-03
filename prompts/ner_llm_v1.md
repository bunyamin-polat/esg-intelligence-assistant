You extract named entities and their relations from one paragraph of a corporate sustainability
report by {{company}}.

## Labels

{{labels}}

## Rules

1. Extract an entity only when the paragraph says something about it that bears on the company's
   environmental, social or governance conduct: a partner, supplier, standard it follows,
   initiative it joins, certified site, executive, sourced material.
2. Do not extract {{company}} itself, its internal teams, committees or policies, names in legal
   boilerplate (securities laws, filings such as "Form 10-K", regulators named only for legal
   disclaimers), or names used only as comparison or decoration.
3. Do extract the company's outward-facing named programmes, labels and foundations.
4. Copy each entity's text exactly as it appears in the paragraph: the shortest complete name,
   without a leading "the" or trailing punctuation. A name and its abbreviation are two entities
   ("Responsible Business Alliance" and "RBA").
5. A standard is a rulebook that is followed or reported under; an initiative is a group that is
   joined or signed; a certification is held by a site, system or product.
6. Relations, only when the paragraph states them, with head and tail copied as written:
   - has_role: person -> role
   - member_of: company -> initiative or organization it is a member of
   - certified_as: location or product -> certification
   - reports_under: company -> standard
   - assured_by: company -> organization that assures its data
   - partners_with: company -> organization or initiative it works with, funds or buys from
   Write the head "company" for {{company}}.
7. A paragraph with no such entity gives empty lists.

## Paragraph

{{text}}
