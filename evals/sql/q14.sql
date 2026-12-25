-- Distinct mammal species photographed in the week of 30 Nov 2026, by reserve of Rio de Janeiro.
select z.reserve_name, count(distinct a.species_id) as species
from iceberg_readonly.bioguardia_biodiversity.mart_bioguardia_species_activity a
join iceberg_readonly.bioguardia_shared.dim_bioguardia_species s on s.species_id = a.species_id
join iceberg_readonly.bioguardia_shared.dim_bioguardia_zones z on z.zone_id = a.zone_id
where a.week_start = date '2026-11-30' and a.method = 'camera_trap'
    and s.taxon_group = 'mammal' and z.uf = 'RJ'
group by z.reserve_name
order by species desc, z.reserve_name
