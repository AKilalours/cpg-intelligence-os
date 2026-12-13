{# Use each folder's schema name exactly (analytics_staging, analytics_marts): those are the only two
   schemas cpgos_analytics may create objects in (migration 0025), so dbt's default prefixing would fail. #}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {{ custom_schema_name if custom_schema_name is not none else target.schema }}
{%- endmacro %}
