-- Blank share of the camera images, week of 30 Nov 2026, by state.
select z.uf, cast(sum(e.blank_image_count) as double) / sum(e.image_count) as blank_rate
from iceberg_readonly.bioguardia_biodiversity.mart_bioguardia_camera_effort e
join iceberg_readonly.bioguardia_shared.dim_bioguardia_zones z on z.zone_id = e.zone_id
where e.week_start = date '2026-11-30'
group by z.uf
order by z.uf
