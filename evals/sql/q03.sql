-- Zone-hours with a patrol per zone in Bahia, 5-11 Oct 2026: the top 5, with any tie at the cut.
with hours as (
    select p.zone_id, count(*) as patrolled_zone_hours
    from iceberg_readonly.bioguardia_operations.mart_bioguardia_patrol_coverage p
    join iceberg_readonly.bioguardia_shared.dim_bioguardia_zones z on z.zone_id = p.zone_id
    where z.uf = 'BA'
        and p.hour_start >= timestamp '2026-10-05' and p.hour_start < timestamp '2026-10-12'
    group by p.zone_id
),
ranked as (
    select *, rank() over (order by patrolled_zone_hours desc) as position
    from hours
)
select zone_id, patrolled_zone_hours
from ranked
where position <= 5
order by patrolled_zone_hours desc, zone_id
