-- Detections in the week of 5 Oct 2026, by method: recording segments and images.
select method, sum(detection_count) as detections
from iceberg_readonly.bioguardia_biodiversity.mart_bioguardia_species_activity
where week_start = date '2026-10-05'
group by method
order by method
