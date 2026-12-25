-- Mean hours to resolution by severity, incidents reported from 30 Nov to 13 Dec 2026.
-- avg() leaves out incidents that are not resolved yet.
select severity, avg(hours_to_resolution) as mean_hours_to_resolution
from iceberg_readonly.bioguardia_operations.mart_bioguardia_incident_lifecycle
where reported_day between date '2026-11-30' and date '2026-12-13'
group by severity
order by severity
