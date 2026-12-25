-- Zone-hours with a patrol per zone in Bahia, 30 Nov-6 Dec 2026: the top 5, with any tie.
with hours as (
    select z.zone_code, count(*) as patrolled_zone_hours
    from iceberg_readonly.bioguardia_operations.mart_bioguardia_patrol_coverage p
    join iceberg_readonly.bioguardia_shared.dim_bioguardia_zones z on z.zone_id = p.zone_id
    where z.uf = 'BA'
        and p.hour_start >= timestamp '2026-11-30' and p.hour_start < timestamp '2026-12-07'
    group by z.zone_code
),
ranked as (
    select *, rank() over (order by patrolled_zone_hours desc) as position
    from hours
)
select zone_code, patrolled_zone_hours
from ranked
where position <= 5
order by patrolled_zone_hours desc, zone_code
