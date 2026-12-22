-- Survival in one zone at each check, every planting month.
select check_day, cast(sum(surviving_seedlings) as double) / sum(seedlings_checked) as survival
from iceberg_readonly.bioguardia_restoration.mart_bioguardia_planting_survival
where zone_id = 'ZON-000569' and seedlings_checked > 0
group by check_day
order by check_day
