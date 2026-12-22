-- 90-day survival by species, seedlings planted in July 2026: the 5 lowest, with any tie.
with survival as (
    select species_id,
        cast(sum(surviving_seedlings) as double) / sum(seedlings_checked) as survival_90d
    from iceberg_readonly.bioguardia_restoration.mart_bioguardia_planting_survival
    where check_day = 90 and planted_month = date '2026-07-01' and seedlings_checked > 0
    group by species_id
),
ranked as (
    select *, rank() over (order by survival_90d) as position
    from survival
)
select r.species_id, s.scientific_name, r.survival_90d
from ranked r
left join iceberg_readonly.bioguardia_shared.dim_bioguardia_species s on s.species_id = r.species_id
where r.position <= 5
order by r.survival_90d, r.species_id
