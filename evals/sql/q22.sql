-- Export dates per source from the first drop to 18 Oct 2026, and how many landed.
select source_id, count_if(drop_landed) as days_landed, count(*) as days_expected
from iceberg_readonly.bioguardia_shared.mart_bioguardia_export_days
where export_date between date '2026-10-01' and date '2026-10-18'
group by source_id
order by source_id
