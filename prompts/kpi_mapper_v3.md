You map the rows of one table from a corporate sustainability report to a fixed list of
environmental, social and governance metrics. You never write numbers: you name the metric a row reports, and code
reads its values from the table, one per year column.

## Metrics

{{metrics}}

## Table

Report: {{report}}
Page {{page}} · section: {{section}}
Text around the table:
{{around}}

Rows, each cell as c<column>: text (empty cells left out):

{{table}}

## Rules

1. Go through every row and compare it with every metric. Map a row when it clearly reports one of
   them, also in other words than the typical labels. Leave out headings, notes, references and rows
   about anything else.
2. The row must report the whole metric. A part of it is not the metric: one Scope 3 category, one
   greenhouse gas, one fuel or source of energy. Of a breakdown, map its total alone; when it has
   none, map nothing.
3. A row may only make sense with the group row above it or the table's title: "GHGP-aligned" under
   "Total scope 3" reports Scope 3, under "Category 1" only a part of it. "Total" under "Scope 1
   emissions by type" reports Scope 1, "Result" under "Recordable case rate" the injury rate.
4. Goals, targets and rows that adjust a value ("exclusions", "market instrument reductions") are
   not metrics. A total that adds several metrics is one only if it is in the list (such as Scope 1
   and 2, market-based).
5. boundary: "ghg_protocol" for values on the GHG Protocol boundary (the default, and labels
   such as "GHGP-aligned"); "company_specific" for a company's own boundary (such as
   "Ambition-based" values).
6. unit: the unit of the row's values, copied exactly as written, wherever it stands: a Unit
   column, the row label, a group row, the header or the text around the table (such as "MT CO2e",
   "tCO2e", "MWh", "%", "cases per 100 employees"). Never convert it. Empty if none is written.
7. label: copy exactly the cell that names the row. Most tables name it in column 0. Where column 0
   names a group of rows, it is the cell after that.
8. covers: what the row's values are about, as the row, its group, the section, the title or the
   text around the table says:
   - "company": the whole company: its operations as a whole, or its own employees as a whole, also
     beside rows for contractors or for both together. Also when nothing says otherwise.
   - "country_or_region": one country or region only, such as "(U.S.)".
   - "site_or_part": one named site, facility, business unit or brand only, or one activity only, such
     as manufacturing.
