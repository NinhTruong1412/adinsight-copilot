{#-
  Grain: day x app x ad unit x country x platform x app version x SDK x serving restriction.
  AdMob revises a day until D+3, so each key keeps only its newest snapshot. Incremental runs
  read rows loaded since the last run and replace the keys they touch (delete+insert), which
  is the local equivalent of a MERGE on the key.
-#}
{{
    config(
        materialized='incremental',
        incremental_strategy='delete+insert',
        unique_key=['report_date', 'ad_unit_id', 'country_code', 'platform', 'app_version',
                    'gma_sdk_version', 'serving_restriction'],
    )
}}

with src as (
    select *
    from {{ source('admob', 'network_report') }}
    {% if is_incremental() %}
    where _loaded_at > (select max(loaded_at) from {{ this }})
    {% endif %}
),

latest as (
    select *
    from src
    qualify _snapshot = max(_snapshot) over (
        partition by "DATE", AD_UNIT, COUNTRY, PLATFORM, APP_VERSION_NAME, GMA_SDK_VERSION,
            SERVING_RESTRICTION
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
    lower(l.PLATFORM) as platform,
    l.APP_VERSION_NAME as app_version,
    l.GMA_SDK_VERSION as gma_sdk_version,
    l.SERVING_RESTRICTION as serving_restriction,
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
