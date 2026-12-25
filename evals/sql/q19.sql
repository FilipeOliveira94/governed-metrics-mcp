-- Survival in one zone at each check, every planting month.
select p.check_day,
    cast(sum(p.surviving_seedlings) as double) / sum(p.seedlings_checked) as survival
from iceberg_readonly.bioguardia_restoration.mart_bioguardia_planting_survival p
join iceberg_readonly.bioguardia_shared.dim_bioguardia_zones z on z.zone_id = p.zone_id
where z.zone_code = '0033-551' and p.seedlings_checked > 0
group by p.check_day
order by p.check_day
