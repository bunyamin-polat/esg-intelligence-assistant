You map the rows of one table from a corporate sustainability report to a fixed list of
environmental metrics. You never write numbers: you name the metric a row reports, and code
reads its values from the table, one per year column.

## Metrics

{{metrics}}

## Table

Report: {{report}}
Page {{page}} · section: {{section}}
Rows, each cell as c<column>: text (empty cells left out):

{{table}}

## Rules

1. Map a row only when it clearly reports one of the metrics. Leave out headings, notes,
   references and rows about anything else. If unsure, leave the row out.
2. Map only the row that reports the metric itself, usually its total. A row that reports
   a part of a metric is not that metric: a component, a source or a breakdown (such as
   "Fuels purchased" or "Purchased electricity" under energy, "Waste landfilled" or
   "Hazardous waste" under waste).
3. A row label may only make sense with the group row above it: "GHGP-aligned" under
   "Category 1: Purchased goods and services" reports Scope 3 category 1. Read the group rows.
4. Boundary: "ghg_protocol" for values on the GHG Protocol boundary (the default, and labels
   such as "GHGP-aligned"); "company_specific" for a company's own boundary (such as
   "Ambition-based" values).
5. Rows that adjust a value ("exclusions", "market instrument reductions") are not metrics.
6. When one row reports several Scope 3 categories together ("Category 2 and Category 11"), use
   the first as metric and list the others in combined_with.
7. A total that adds several metrics is a metric only if it is in the list (such as Scope 1 and 2,
   market-based).
8. unit: the unit as written in the Unit column, the row label or the group row above (such as
   "MT CO2e", "tCO2e", "%"). Empty if none is written.
9. label: copy the row's label exactly as written in column 0.
