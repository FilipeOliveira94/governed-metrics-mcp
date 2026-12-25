-- Patrol minutes per local day, 23-29 Nov 2026.
select date(hour_start) as day, sum(patrol_minutes) as patrol_minutes
from iceberg_readonly.bioguardia_operations.mart_bioguardia_patrol_coverage
where hour_start >= timestamp '2026-11-23' and hour_start < timestamp '2026-11-30'
group by date(hour_start)
order by day
