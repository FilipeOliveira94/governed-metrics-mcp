-- Patrol minutes in August 2026: NULL, because no row exists.
select sum(patrol_minutes) as patrol_minutes
from iceberg_readonly.bioguardia_operations.mart_bioguardia_patrol_coverage
where hour_start >= timestamp '2026-08-01' and hour_start < timestamp '2026-09-01'
