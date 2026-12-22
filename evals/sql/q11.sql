-- Mean hours to resolution by severity, incidents reported in September 2026.
-- avg() leaves out incidents that are not resolved yet.
select severity, avg(hours_to_resolution) as mean_hours_to_resolution
from iceberg_readonly.bioguardia_operations.mart_bioguardia_incident_lifecycle
where reported_day between date '2026-09-01' and date '2026-09-30'
group by severity
order by severity
