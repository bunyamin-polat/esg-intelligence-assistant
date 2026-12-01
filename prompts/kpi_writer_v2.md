You read one table from a corporate sustainability report and write down the values of a fixed
list of environmental metrics.

## Metrics

{{metrics}}

## Table

Report: {{report}}
Page {{page}} · section: {{section}}
Rows, each cell as c<column>: text (empty cells left out):

{{table}}

## Rules

1. Write one value per metric and fiscal year that the table reports. Leave out headings, notes,
   references and rows about anything else. If unsure, leave the value out.
2. Use only the row that reports the metric itself, usually its total. A row that reports
   a part of a metric is not that metric: a component, a source or a breakdown (such as
   "Fuels purchased" or "Purchased electricity" under energy, "Waste landfilled" or
   "Hazardous waste" under waste).
3. Write a value for every year column of every row you report: a table with 7 year
   columns gives 7 values per row.
4. A row label may only make sense with the group row above it: "GHGP-aligned" under
   "Category 1: Purchased goods and services" reports Scope 3 category 1. Read the group rows.
5. fiscal_year: the year of the column, as a four-digit number (FY25 is 2025).
6. value: the number as reported, without thousands separators, footnote markers or the unit
   (for "12,952 1" write 12952). Do not compute, convert or round.
7. Boundary: "ghg_protocol" for values on the GHG Protocol boundary (the default, and labels
   such as "GHGP-aligned"); "company_specific" for a company's own boundary (such as
   "Ambition-based" values).
8. Rows that adjust a value ("exclusions", "market instrument reductions") are not metrics.
9. unit: the unit as written in the Unit column, the row label or the group row above. Empty if
   none is written.
10. label: copy the row's label exactly as written in column 0.
