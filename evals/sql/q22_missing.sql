-- Export dates from 1 to 18 Oct 2026 whose drop did not land.
select source_id, export_date as day
from iceberg_readonly.bioguardia_shared.mart_bioguardia_export_days
where export_date between date '2026-10-01' and date '2026-10-18' and not drop_landed
order by source_id, export_date
