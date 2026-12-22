-- Above-ground carbon stock of one reserve, September 2026.
select sum(c.agb_carbon_stock_mg) as agb_carbon_stock
from iceberg_readonly.bioguardia_restoration.mart_bioguardia_carbon_stock c
join iceberg_readonly.bioguardia_shared.dim_bioguardia_zones z on z.zone_id = c.zone_id
where z.reserve_name = 'Parque Estadual Serra dos Bugios' and c.month_start = date '2026-09-01'
