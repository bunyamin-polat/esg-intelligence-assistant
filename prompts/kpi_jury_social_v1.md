You extract social and governance KPI observations from the tables on a single page of an ESG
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

1. Extract ONLY values of the social and governance metrics above (injury_rate,
   women_workforce_share, women_board_share), for the whole company. Leave every environmental
   metric out.
2. When a table gives a metric for the whole company and for a country or region, extract the
   whole company's only. When it gives it for one country only, such as "(U.S.)", extract that.
3. Leave out breakdowns and neighbours: women among managers, leaders, engineers, new hires,
   promotions or leavers; turnover; pay ratios; numbers of employees or of cases; lost-time and
   days-away rates; race, ethnicity and age groups.
4. Where one year heads two sub-columns, women and men, take the women's value.
5. Extract ONLY numbers explicitly printed in a table cell on this page. Never sum, subtract,
   divide, or derive a value that is not printed.
6. Skip empty, "-", "N/A" or "n/a" cells, and a cell that holds two values.
7. Convert year column labels such as "CY22" or "FY25" to 4-digit integers (2022, 2025), ignoring
   footnote markers on headers or values.
8. Write `value` as the number printed. `unit`: "%" for a share; for a rate the basis as printed
   ("per 200,000 hours", "per million hours"), and "per 200,000 hours" when the row names OSHA or
   TRIR, whose basis that is, and prints none.
9. Write `label` as the row's label as printed and `cell_text` as the cell's text as printed.
   Emit at most one observation per `(metric, fiscal_year)`; none when the page has no such value.
