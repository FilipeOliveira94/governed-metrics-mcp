-- Survival at each check, seedlings planted in October 2025.
select check_day, cast(sum(surviving_seedlings) as double) / sum(seedlings_checked) as survival
from iceberg_readonly.bioguardia_restoration.mart_bioguardia_planting_survival
where planted_month = date '2025-10-01' and seedlings_checked > 0
group by check_day
order by check_day
