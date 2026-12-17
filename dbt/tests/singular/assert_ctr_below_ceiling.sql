-- CTR per app x day x format stays under var('ctr_max') (cells with enough impressions for
-- the rate to mean something).
select report_date, app_id, format, sum(clicks) / sum(impressions) as ctr
from {{ ref('fct_admob_network_daily') }}
group by all
having sum(impressions) >= 1000 and sum(clicks) / sum(impressions) > {{ var('ctr_max') }}
