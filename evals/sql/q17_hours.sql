-- Zone-hours with a patrol in one reserve, 5-11 Oct 2026.
select count(*) as patrolled_zone_hours
from iceberg_readonly.bioguardia_operations.mart_bioguardia_patrol_coverage p
join iceberg_readonly.bioguardia_shared.dim_bioguardia_zones z on z.zone_id = p.zone_id
where z.reserve_name = 'Parque Estadual Serra dos Bugios'
    and p.hour_start >= timestamp '2026-10-05' and p.hour_start < timestamp '2026-10-12'
