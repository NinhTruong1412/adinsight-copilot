select
    experiment_id,
    app_id,
    name as experiment_name,
    start_date,
    end_date,
    variant,
    is_control,
    users,
    metric,
    value,
    ci_low,
    ci_high,
    decision,
    data_source
from {{ source('exp', 'experiment_results') }}
