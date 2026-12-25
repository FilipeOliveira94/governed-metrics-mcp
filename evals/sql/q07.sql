-- Above-ground carbon stock of one reserve, November 2026.
select sum(c.agb_carbon_stock_mg) as agb_carbon_stock
from iceberg_readonly.bioguardia_restoration.mart_bioguardia_carbon_stock c
join iceberg_readonly.bioguardia_shared.dim_bioguardia_zones z on z.zone_id = c.zone_id
where z.reserve_name = 'Estação Ecológica Serra do Caxinguelê'
    and c.month_start = date '2026-11-01'
