-- The 10 zones with the largest fall in patrol minutes, 7-13 Dec against 30 Nov-6 Dec 2026.
-- A zone with no row in a week had no patrol there: 0 minutes. Ties go to the lower zone code.
with minutes as (
    select
        zone_id,
        round(sum(if(hour_start < timestamp '2026-12-07', patrol_minutes, 0)), 6) as last_week,
        round(sum(if(hour_start >= timestamp '2026-12-07', patrol_minutes, 0)), 6) as this_week
    from iceberg_readonly.bioguardia_operations.mart_bioguardia_patrol_coverage
    where hour_start >= timestamp '2026-11-30' and hour_start < timestamp '2026-12-14'
    group by zone_id
),
survival as (
    select zone_id, sum(surviving_seedlings) as surviving, sum(seedlings_checked) as checked
    from iceberg_readonly.bioguardia_restoration.mart_bioguardia_planting_survival
    where check_day = 90 and seedlings_checked > 0
    group by zone_id
)
select z.zone_code, m.last_week as minutes_last_week, m.this_week as minutes_this_week,
    m.this_week - m.last_week as change, cast(s.surviving as double) / s.checked as survival_90d
from minutes m
join iceberg_readonly.bioguardia_shared.dim_bioguardia_zones z on z.zone_id = m.zone_id
left join survival s on s.zone_id = m.zone_id
where m.this_week < m.last_week
order by round(m.this_week - m.last_week, 6), z.zone_code
limit 10
