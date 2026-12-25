-- 365-day survival by state, seedlings planted in November 2025.
select z.uf, cast(sum(p.surviving_seedlings) as double) / sum(p.seedlings_checked) as survival_365d
from iceberg_readonly.bioguardia_restoration.mart_bioguardia_planting_survival p
join iceberg_readonly.bioguardia_shared.dim_bioguardia_zones z on z.zone_id = p.zone_id
where p.check_day = 365 and p.planted_month = date '2025-11-01' and p.seedlings_checked > 0
group by z.uf
order by z.uf
