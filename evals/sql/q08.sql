-- Deforestation alerts detected in September 2026, by sensor.
select sensor, count(*) as alerts, count_if(validation_status = 'confirmed') as confirmed_alerts
from iceberg_readonly.bioguardia_operations.mart_bioguardia_alert_response
where detected_on between date '2026-09-01' and date '2026-09-30'
group by sensor
order by sensor
