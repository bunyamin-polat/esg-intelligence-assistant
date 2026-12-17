You extract structured environmental KPI observations from the tables on a single page of an ESG
report, looking at an image of the page, to build an independent reference evaluation set.

## Schema metrics

{{metrics}}

## Report context

- Report: {{report}}
- Page: {{page}}

## Page {{page}}

The page is the image below: read its tables as printed, each value in the column of its year,
and its notes and footnotes.

## Rules

1. Extract ONLY company-wide totals on the standard GHG Protocol boundary that match one of the
   schema metrics above.
2. Ignore breakdowns, sub-components, intensities, percentage changes/reductions, targets, and
   social or financial rows (for example: emissions by geography or source, Scope 3 upstream vs.
   downstream or single categories, hazardous vs. non-hazardous waste, water by source or
   discharge, electricity-only or fuel-only energy sub-rows, per-revenue intensities).
3. Extract ONLY numbers explicitly printed in a table cell on this page. Never sum, subtract,
   divide, or derive a value that is not printed in the table.
4. Skip empty, "-", "N/A", or "n/a" cells.
5. Convert year column labels such as "CY22" or "FY25" to 4-digit integers (2022, 2025), ignoring
   footnote markers on headers or values.
6. Write `value` as the exact numeric value printed in the cell and `unit` as the exact unit stated
   by the table's unit column, row label, or group heading (do not convert or rescale units).
7. Include `scope1_2_market` only when a table explicitly prints a combined Scope 1 + Scope 2
   (market-based) total row.
8. Use `scope2_market` only for market-based Scope 2 and `scope2_location` only for location-based
   Scope 2 (check the row label and page notes).
9. Write `label` as the row's label as printed in the table and `cell_text` as the cell's text as
   printed. Emit at most one observation per `(metric, fiscal_year)`.
