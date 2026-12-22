-- 90-day survival, seedling-weighted: the same 10 zones together, against every zone.
with minutes as (
    select
        zone_id,
        sum(if(hour_start < timestamp '2026-10-12', patrol_minutes, 0)) as minutes_last_week,
        sum(if(hour_start >= timestamp '2026-10-12', patrol_minutes, 0)) as minutes_this_week
    from iceberg_readonly.bioguardia_operations.mart_bioguardia_patrol_coverage
    where hour_start >= timestamp '2026-10-05' and hour_start < timestamp '2026-10-19'
    group by zone_id
),
ten_zones as (
    select *, minutes_this_week - minutes_last_week as change
    from minutes
    order by minutes_this_week - minutes_last_week, zone_id
    limit 10
),
survival as (
    select zone_id, sum(surviving_seedlings) as surviving, sum(seedlings_checked) as checked
    from iceberg_readonly.bioguardia_restoration.mart_bioguardia_planting_survival
    where check_day = 90 and seedlings_checked > 0
    group by zone_id
)
select 'ten_zones' as scope, cast(sum(s.surviving) as double) / sum(s.checked) as survival_90d
from survival s
join ten_zones t on t.zone_id = s.zone_id
union all
select 'all_zones', cast(sum(surviving) as double) / sum(checked)
from survival
order by scope desc
