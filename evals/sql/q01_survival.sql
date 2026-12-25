-- 90-day survival, seedling-weighted: the 10 zones of q01_planted together, against every zone.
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
),
ten_zones as (
    select m.zone_id
    from minutes m
    join iceberg_readonly.bioguardia_shared.dim_bioguardia_zones z on z.zone_id = m.zone_id
    join survival s on s.zone_id = m.zone_id
    where m.this_week < m.last_week
    order by round(m.this_week - m.last_week, 6), z.zone_code
    limit 10
)
select 'ten_planted_zones' as scope,
    cast(sum(s.surviving) as double) / sum(s.checked) as survival_90d
from survival s
join ten_zones t on t.zone_id = s.zone_id
union all
select 'all_zones', cast(sum(surviving) as double) / sum(checked)
from survival
order by scope desc
