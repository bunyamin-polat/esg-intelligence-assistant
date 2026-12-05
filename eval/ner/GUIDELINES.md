# Annotation guidelines: entities in sustainability reports

These rules define the gold sets in this folder (`eval/ner/<doc_id>.yaml`). They decide what a model is scored against, so a model that extracts more than the rules allow loses precision.

## Scope

- **Pages and elements:** only the pages a gold file lists are annotated. On those pages, every heading, paragraph, list item, caption and footnote of the clean output is read. Tables and chart text are left out.
- **Relevance:** an entity is annotated only when the report says something about it that bears on the company's environmental, social or governance conduct. Examples are a partner in a programme, a standard the report follows, a site with a certification, an executive who oversees sustainability, or a material the company sources responsibly.
  - Names in legal boilerplate (forward-looking statements, securities law, filings such as "Form 10-K") are not annotated.
  - Names used only as decoration ("the era of AI") are not annotated.
  - Navigation text is not annotated.
- **The reporting company itself** ("NVIDIA", "Google", "Amazon", "Apple", "Microsoft") is not annotated as an entity. It is the subject of the whole report. Its internal teams, committees and policies are not annotated either ("NCG Committee", "Human Rights Policy"). Its outward-facing named programmes, labels and foundations are annotated ("Climate Pledge Friendly" as a `standard`, "Wellness4All" and "NVIDIA Foundation" as an `organization`).

## Labels

Until experiment E10 the set had ten labels. `initiative` was then merged into `organization`, and `certification` into `standard`. These two pairs were where the model and the annotation disagreed most, and the line between them was hard to draw even by hand: is the Responsible Business Alliance an organization or an initiative? The gold files were relabelled by these two mappings alone; no entity was added or removed.

| Label | What | Examples |
| --- | --- | --- |
| `person` | A named person | Jensen Huang |
| `role` | A job title or board role, only when attached to a named person or a named body's position in the report | Founder and CEO, Chief Sustainability Officer |
| `organization` | A named external organization: supplier, customer, partner, NGO, university, government body, auditor, standard setter; and a named coalition, alliance, association, network, pledge or programme that companies join or sign | TSMC, Princeton University, National Science Foundation, Responsible Business Alliance, Science Based Targets initiative, RE100 |
| `location` | A named place where the company operates, sources or acts: country, region, city, campus, site | Santa Clara, CA; Yokneam, Israel; Bangladesh |
| `standard` | A named framework, standard, regulation, convention or set of principles the report follows, uses or aligns with; and a named certification or label something holds | GRI, SASB, TCFD, ISO 14067, UN Guiding Principles on Business and Human Rights, ISO 14001, LEED Gold, FSC |
| `product` | A named product, platform or service of the company or another, when the report makes an ESG statement about it | NVIDIA Earth-2, GB200 NVL72, HGX H100 |
| `material` | A named material or substance the report discusses | cobalt, recycled aluminum, propylene glycol |
| `technology` | A named environmental or energy technology the report describes | closed-loop liquid cooling, solar panels |

## Boundaries

- Annotate the **shortest complete name**, without leading articles or trailing punctuation: "Responsible Business Alliance", not "the Responsible Business Alliance (RBA)".
- **A name and its abbreviation are two mentions:** "Responsible Business Alliance" and "RBA" are both annotated, with the same label.
- **A role belongs with a person:** "our Chief Sustainability Officer" without a name is not annotated.
- **Every mention counts:** an entity text annotated in an element covers every occurrence of that exact text in the element, as a whole word, except inside a longer annotated name ("Earth-2" inside "NVIDIA Earth-2" is one mention, the longer one).
- **Events are not a label:** summits, forums and conferences are not annotated; an organization named in an event's name is.
