-- Incidents reported 5-11 Oct 2026 by type, and how many are closed or dismissed.
select incident_type, count(*) as incidents, count_if(is_resolved) as resolved_incidents
from iceberg_readonly.bioguardia_operations.mart_bioguardia_incident_lifecycle
where reported_day between date '2026-10-05' and date '2026-10-11'
group by incident_type
order by incidents desc, incident_type
