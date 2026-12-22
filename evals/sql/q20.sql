-- Patrol minutes per local day, 12-18 Oct 2026.
select date(hour_start) as day, sum(patrol_minutes) as patrol_minutes
from iceberg_readonly.bioguardia_operations.mart_bioguardia_patrol_coverage
where hour_start >= timestamp '2026-10-12' and hour_start < timestamp '2026-10-19'
group by date(hour_start)
order by day
