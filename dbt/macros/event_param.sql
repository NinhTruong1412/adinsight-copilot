{#-
  Value of one key in a GA4 / Firebase `event_params` array.
  kind: string | int | float | double. GA4 sends numbers in whichever field the SDK picked
  (`value` can land in int_value, float_value or double_value), so `number` coalesces all three.
-#}
{% macro event_param(key, kind) -%}
    {%- set param = "list_filter(event_params, lambda p: p.key = '" ~ key ~ "')[1].value" -%}
    {%- if kind == 'number' -%}
        coalesce({{ param }}.double_value, {{ param }}.float_value, {{ param }}.int_value::double)
    {%- else -%}
        {{ param }}.{{ kind }}_value
    {%- endif -%}
{%- endmacro %}
