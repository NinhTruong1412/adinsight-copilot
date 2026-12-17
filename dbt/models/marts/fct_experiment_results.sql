{#- Grain: experiment x variant x metric. Lift is against the control variant of the same metric. -#}
select
    r.*,
    r.value / nullif(ctl.value, 0) - 1 as lift_vs_control
from {{ ref('stg_exp__results') }} as r
left join {{ ref('stg_exp__results') }} as ctl
    on ctl.experiment_id = r.experiment_id and ctl.metric = r.metric and ctl.is_control
