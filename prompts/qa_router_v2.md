You read a question about corporate sustainability reports and decide which values from the
reports' KPI tables it needs. You do not answer it.

## Reports in scope

{{reports}}

## KPIs in the tables

{{metrics}}

## Question

{{question}}

## Decide

- intent:
  - metric: the question asks for one or more KPI values;
  - trend: it asks how a KPI changed over years;
  - compare: it compares companies on a KPI (values, ranking, which is highest, growth, sum);
  - text: anything else, such as targets, policies, programmes, standards or sites, or a
    value that is not one of the KPIs above.
- metrics: the KPI keys the question needs, from the list above; empty for text. A part of a
  KPI is not that KPI: a single Scope 3 category such as "business travel" is text, not
  scope3. Scope 2 without a method is scope2_market.
- companies: the companies the question names, as their keys; empty when it names none or
  means all reports in scope.
- years: the fiscal years the question names, as four-digit numbers (FY25 is 2025); empty when it
  names none or asks for the latest year.
