-- Mean days from detection to validation, alerts detected in September 2026, by sensor.
-- avg() leaves out alerts that are not validated yet.
select sensor, avg(cast(days_to_validation as double)) as mean_days_to_validation
from iceberg_readonly.bioguardia_operations.mart_bioguardia_alert_response
where detected_on between date '2026-09-01' and date '2026-09-30'
group by sensor
order by sensor
