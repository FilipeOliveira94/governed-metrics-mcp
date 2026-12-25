-- Incidents reported 30 Nov-6 Dec 2026 by type, and how many are closed or dismissed.
select incident_type, count(*) as incidents, count_if(is_resolved) as resolved_incidents
from iceberg_readonly.bioguardia_operations.mart_bioguardia_incident_lifecycle
where reported_day between date '2026-11-30' and date '2026-12-06'
group by incident_type
order by incidents desc, incident_type
