-- Camera-trap images, week of 23 Nov against week of 16 Nov 2026.
select
    sum(if(week_start = date '2026-11-16', image_count, 0)) as images_week_before,
    sum(if(week_start = date '2026-11-23', image_count, 0)) as images_that_week,
    sum(if(week_start = date '2026-11-23', image_count, -image_count)) as change
from iceberg_readonly.bioguardia_biodiversity.mart_bioguardia_camera_effort
where week_start in (date '2026-11-16', date '2026-11-23')
