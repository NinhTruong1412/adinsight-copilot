{#- Day-grain spine MetricFlow uses for cumulative metrics and gap filling. -#}
select unnest(generate_series(date '2025-01-01', date '2027-12-31', interval 1 day))::date as date_day
