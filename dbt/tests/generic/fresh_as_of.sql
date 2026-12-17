{#-
  Source freshness against the simulated as-of date (var `as_of`), not the wall clock:
  - the newest `loaded_at_column` is no later than as_of + max_lag_days (no future loads), and
  - the newest `date_expression` reaches as_of - 1 (yesterday's data has arrived).
-#}
{% test fresh_as_of(model, loaded_at_column, date_expression) %}
with stats as (
    select
        max({{ loaded_at_column }}) as last_loaded_at,
        max({{ date_expression }}) as last_day
    from {{ model }}
)
select *
from stats
where last_day is null
   or last_day < date '{{ var("as_of") }}' - interval 1 day
   or last_loaded_at > timestamptz '{{ var("as_of") }} 00:00:00+00'
        + interval {{ var("freshness_max_lag_days") }} day
{% endtest %}
