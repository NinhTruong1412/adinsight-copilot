{% macro micros_to_usd(column) -%}
    ({{ column }} / 1000000.0)
{%- endmacro %}
