-- Camera-trap images, week of 12 Oct against week of 5 Oct 2026.
select
    sum(if(week_start = date '2026-10-05', image_count, 0)) as images_last_week,
    sum(if(week_start = date '2026-10-12', image_count, 0)) as images_this_week,
    sum(if(week_start = date '2026-10-12', image_count, -image_count)) as change
from iceberg_readonly.bioguardia_biodiversity.mart_bioguardia_camera_effort
where week_start in (date '2026-10-05', date '2026-10-12')
