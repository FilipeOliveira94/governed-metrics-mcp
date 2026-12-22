-- The 10 zones with the largest fall in patrol minutes, 12-18 Oct against 5-11 Oct 2026.
-- A zone with no row in a week had no patrol there: 0 minutes. Ties go to the lower zone_id.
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
select t.zone_id, t.minutes_last_week, t.minutes_this_week, t.change,
    cast(s.surviving as double) / s.checked as survival_90d
from ten_zones t
left join survival s on s.zone_id = t.zone_id
order by t.change, t.zone_id
