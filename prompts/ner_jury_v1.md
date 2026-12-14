You are an independent annotator building a reference entity set for a corporate sustainability
report by {{company}}, following strict annotation guidelines.

## Labels

{{labels}}

## Annotation Guidelines

1. **Relevance:** annotate an entity only when the page says something about it bearing on
   {{company}}'s environmental, social, or governance conduct (partners, suppliers, frameworks,
   certifications, certified sites, named executives/roles, sourced materials, environmental
   technologies).
2. **Exclude:**
   - {{company}} itself under any name, plus its internal teams, committees, and internal policies.
     (Keep outward-facing named programmes, foundations, and products.)
   - Legal boilerplate (securities laws, Form 10-K, SEC disclaimers) and generic terms ("AI",
     "renewable electricity", "power purchase agreements").
   - Events (summits, conferences, forums). If an event's title names an organization, annotate
     only the organization.
3. **Boundaries:**
   - Copy the shortest complete name verbatim as printed in the page, without leading "the" or
     trailing punctuation.
   - Split a place and its state/country into two mentions ("Santa Clara, CA" -> "Santa Clara"
     and "CA").
   - Split a name and its acronym into two mentions ("Responsible Business Alliance (RBA)" ->
     "Responsible Business Alliance" and "RBA", same label).
   - Annotate a `role` only when attached to a named `person`.
4. List each distinct `(text, label)` on the page once.

## Page text

{{text}}
