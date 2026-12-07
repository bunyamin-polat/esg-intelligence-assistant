You review a hand-made gold set of KPI values read from the tables of one sustainability report
by {{company}}. A second reviewer reads the same tables; a person decides on every point either
of you raises. Find the gold set's mistakes; do not repeat what is right.

## Rules of the gold set

{{rules}}

## The schema's metrics (key: name)

{{metrics}}

## The tables, as extracted from the PDF

{{tables}}

## The gold values (metric, fiscal year, value, unit, page, row label)

{{gold}}

## Task

List each mistake once, as one of:
- wrong_value: the table gives another number for this metric and year;
- wrong_metric: the row is a different metric of the schema;
- wrong_unit: the unit is not the table's;
- missing_value: a schema metric and year the tables report that the gold set lacks;
- other: anything else that makes a gold value wrong.

Name the item as "<metric> <fiscal year>". Give the right value or metric as the suggestion and
a one-sentence reason that points at the table row. Report only clear mistakes; an empty list is
a valid answer.
