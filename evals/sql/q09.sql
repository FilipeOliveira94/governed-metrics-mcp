-- Mean days from detection to validation, alerts detected from 30 Nov to 13 Dec 2026, by sensor.
-- avg() leaves out alerts that are not validated yet.
select sensor, avg(cast(days_to_validation as double)) as mean_days_to_validation
from iceberg_readonly.bioguardia_operations.mart_bioguardia_alert_response
where detected_on between date '2026-11-30' and date '2026-12-13'
group by sensor
order by sensor
