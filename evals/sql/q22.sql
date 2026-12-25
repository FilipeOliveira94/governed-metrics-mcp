-- Export dates per source from the first export to 13 Dec 2026, and how many landed.
select source_id, count_if(drop_landed) as days_landed, count(*) as days_expected
from iceberg_readonly.bioguardia_shared.mart_bioguardia_export_days
where export_date between date '2026-11-01' and date '2026-12-13'
group by source_id
order by source_id
