-- Deforestation alerts detected from 30 Nov to 13 Dec 2026, by sensor.
select sensor, count(*) as alerts, count_if(validation_status = 'confirmed') as confirmed_alerts
from iceberg_readonly.bioguardia_operations.mart_bioguardia_alert_response
where detected_on between date '2026-11-30' and date '2026-12-13'
group by sensor
order by sensor
