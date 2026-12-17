-- MMP installs equal Firebase first_open events per app x day x country.
with mmp as (
    select app_id, install_date as d, country_code, count(*) as n
    from {{ ref('stg_ua__mmp_installs') }}
    group by all
),

fb as (
    select app_id, event_date as d, country_code, count(*) as n
    from {{ ref('stg_firebase__events') }}
    where event_name = 'first_open'
    group by all
)

select *
from mmp
full outer join fb using (app_id, d, country_code)
where coalesce(mmp.n, 0) <> coalesce(fb.n, 0)
