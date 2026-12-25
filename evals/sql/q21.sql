-- Patrol minutes in September 2026: NULL, because no row exists.
select sum(patrol_minutes) as patrol_minutes
from iceberg_readonly.bioguardia_operations.mart_bioguardia_patrol_coverage
where hour_start >= timestamp '2026-09-01' and hour_start < timestamp '2026-10-01'
