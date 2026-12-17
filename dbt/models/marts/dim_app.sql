select
    a.app_id,
    a.app_name,
    a.genre,
    a.bundle_id,
    a.admob_app_id,
    a.aliases,
    min(r.release_date) as first_release_date
from {{ ref('stg_ref__apps') }} as a
left join {{ ref('stg_ops__app_releases') }} as r on r.app_id = a.app_id
group by all
