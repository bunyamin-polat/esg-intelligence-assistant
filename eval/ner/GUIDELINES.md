# Annotation guidelines: entities and relations in sustainability reports

These rules define the gold sets in this folder (`eval/ner/<doc_id>.yaml`). They decide what a model is scored against, so a model that extracts more than the rules allow loses precision.

## Scope

- **Pages and elements:** only the pages a gold file lists are annotated. On those pages, every heading, paragraph, list item, caption and footnote of the clean output is read. Tables and chart text are left out.
- **Relevance:** an entity is annotated only when the report says something about it that bears on the company's environmental, social or governance conduct. Examples are a partner in a programme, a standard the report follows, a site with a certification, an executive who oversees sustainability, or a material the company sources responsibly.
  - Names in legal boilerplate (forward-looking statements, securities law, filings such as "Form 10-K") are not annotated.
  - Names used only as decoration ("the era of AI") are not annotated.
  - Navigation text is not annotated.
- **The reporting company itself** ("NVIDIA", "Google", "Amazon", "Apple", "Microsoft") is not annotated as an entity. It is the subject of the whole report. Its internal teams, committees and policies are not annotated either ("NCG Committee", "Human Rights Policy"). Its outward-facing named programmes, labels and foundations are annotated ("Climate Pledge Friendly" as a `certification`, "Wellness4All" as an `initiative`, "NVIDIA Foundation" as an `organization`).

## Labels

| Label | What | Examples |
| --- | --- | --- |
| `person` | A named person | Jensen Huang |
| `role` | A job title or board role, only when attached to a named person or a named body's position in the report | Founder and CEO, Chief Sustainability Officer |
| `organization` | A named external organization: supplier, customer, partner, NGO, university, government body, auditor, standard setter | TSMC, Princeton University, National Science Foundation |
| `location` | A named place where the company operates, sources or acts: country, region, city, campus, site | Santa Clara, CA; Yokneam, Israel; Bangladesh |
| `standard` | A named framework, standard, regulation, convention or set of principles the report follows, uses or aligns with | GRI, SASB, TCFD, ISO 14067, UN Guiding Principles on Business and Human Rights |
| `certification` | A named certification or label something holds | ISO 14001 (as a certified system), LEED Gold, FSC |
| `initiative` | A named coalition, membership, alliance, pledge or multi-party programme | Science Based Targets initiative, Responsible Business Alliance, UN Global Compact, RE100 |
| `product` | A named product, platform or service of the company or another, when the report makes an ESG statement about it | NVIDIA Earth-2, GB200 NVL72, HGX H100 |
| `material` | A named material or substance the report discusses | cobalt, recycled aluminum, propylene glycol |
| `technology` | A named environmental or energy technology the report describes | closed-loop liquid cooling, solar panels |

## Boundaries

- Annotate the **shortest complete name**, without leading articles or trailing punctuation: "Responsible Business Alliance", not "the Responsible Business Alliance (RBA)".
- **A name and its abbreviation are two mentions:** "Responsible Business Alliance" and "RBA" are both annotated, with the same label.
- **A standard versus a certification:**
  - "certified to ISO 14001" makes ISO 14001 a `certification`;
  - "aligned with ISO 14067" or "conformance with the ISO 14067:2018 standard" makes it a `standard`.
- **A role belongs with a person:** "our Chief Sustainability Officer" without a name is not annotated.
- **Every mention counts:** an entity text annotated in an element covers every occurrence of that exact text in the element, as a whole word, except inside a longer annotated name ("Earth-2" inside "NVIDIA Earth-2" is one mention, the longer one).
- **Events are not a label:** summits, forums and conferences are not annotated; an organization named in an event's name is.

## Relations

| Relation | Head → tail | Example |
| --- | --- | --- |
| `has_role` | person → role | Jensen Huang → Founder and CEO |
| `member_of` | the company → initiative (the head is written `company`) | company → Responsible Business Alliance |
| `certified_as` | location or product → certification | Santa Clara, CA → LEED Gold |
| `reports_under` | the company → standard | company → GRI |
| `assured_by` | the company → organization that assures its data | company → (an audit firm) |
| `partners_with` | the company → organization or initiative it works with, funds or supplies from | company → TSMC |

A relation is annotated only when the text states it, and its head and tail sit in the same element. A relation's name may list the names it accepts, such as a full name and its abbreviation.
