-- Distinct species photographed by camera traps in the week of 5 Oct 2026, by taxon group.
select s.taxon_group, count(distinct a.species_id) as species
from iceberg_readonly.bioguardia_biodiversity.mart_bioguardia_species_activity a
join iceberg_readonly.bioguardia_shared.dim_bioguardia_species s on s.species_id = a.species_id
where a.week_start = date '2026-10-05' and a.method = 'camera_trap'
group by s.taxon_group
order by s.taxon_group
