-- Export dates from 1 Nov to 13 Dec 2026 whose export did not land.
select source_id, export_date as day
from iceberg_readonly.bioguardia_shared.mart_bioguardia_export_days
where export_date between date '2026-11-01' and date '2026-12-13' and not drop_landed
order by source_id, export_date
