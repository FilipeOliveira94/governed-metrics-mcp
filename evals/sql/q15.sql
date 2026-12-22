-- Blank share of the camera images, week of 5 Oct 2026, by zone type.
select z.zone_type, cast(sum(e.blank_image_count) as double) / sum(e.image_count) as blank_rate
from iceberg_readonly.bioguardia_biodiversity.mart_bioguardia_camera_effort e
join iceberg_readonly.bioguardia_shared.dim_bioguardia_zones z on z.zone_id = e.zone_id
where e.week_start = date '2026-10-05'
group by z.zone_type
order by z.zone_type
