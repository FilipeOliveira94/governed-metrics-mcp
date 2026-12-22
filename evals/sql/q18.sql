-- Fines issued in September 2026.
select sum(fine_amount_brl) as fines
from iceberg_readonly.bioguardia_operations.mart_bioguardia_enforcement_outcomes
where issued_month = date '2026-09-01'
