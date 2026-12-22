-- Naive occupancy of one species, week of 5 Oct 2026, pooled over the zones that saw it.
select cast(sum(o.camera_days_detected) as double) / sum(o.camera_days_active) as naive_occupancy
from iceberg_readonly.bioguardia_biodiversity.mart_bioguardia_camera_occupancy o
join iceberg_readonly.bioguardia_shared.dim_bioguardia_species s on s.species_id = o.species_id
where s.scientific_name = 'Coriodon sulina' and o.week_start = date '2026-10-05'
