{#- Grain: day x app x ad unit x ad source x mediation group x country. Newest snapshot per key. -#}
{{
    config(
        materialized='incremental',
        incremental_strategy='delete+insert',
        unique_key=['report_date', 'ad_unit_id', 'ad_source_id', 'mediation_group', 'country_code'],
    )
}}

with src as (
    select *
    from {{ source('admob', 'mediation_report') }}
    {% if is_incremental() %}
    where _loaded_at > (select max(loaded_at) from {{ this }})
    {% endif %}
),

latest as (
    select *
    from src
    qualify _snapshot = max(_snapshot) over (
        partition by "DATE", AD_UNIT, AD_SOURCE_ID, MEDIATION_GROUP, COUNTRY
    )
)

select
    strptime(l."DATE", '%Y%m%d')::date as report_date,
    a.app_id,
    l.APP as admob_app_id,
    l.AD_UNIT as ad_unit_id,
    l.AD_UNIT_NAME as ad_unit_name,
    lower(l.FORMAT) as format,
    l.COUNTRY as country_code,
    l.AD_SOURCE_ID as ad_source_id,
    l.AD_SOURCE as ad_source_name,
    l.MEDIATION_GROUP as mediation_group,
    l.AD_REQUESTS as ad_requests,
    l.MATCHED_REQUESTS as matched_requests,
    l.IMPRESSIONS as impressions,
    l.CLICKS as clicks,
    l.ESTIMATED_EARNINGS as earnings_micros,
    {{ micros_to_usd('l.ESTIMATED_EARNINGS') }} as earnings_usd,
    l._snapshot as snapshot,
    l._snapshot < {{ var('admob_final_snapshot') }} as is_estimated,
    l._loaded_at as loaded_at
from latest as l
inner join {{ ref('stg_ref__apps') }} as a on a.admob_app_id = l.APP
