-- Infraction notices and fines issued in September 2026, by infraction type.
select infraction_type, sum(notices) as notices, sum(fine_amount_brl) as fines
from iceberg_readonly.bioguardia_operations.mart_bioguardia_enforcement_outcomes
where issued_month = date '2026-09-01'
group by infraction_type
order by infraction_type
