-- Total carbon stock by zone type, September 2026. Zones without both measures are NULL.
select z.zone_type, sum(c.total_carbon_stock_mg) as total_carbon_stock
from iceberg_readonly.bioguardia_restoration.mart_bioguardia_carbon_stock c
join iceberg_readonly.bioguardia_shared.dim_bioguardia_zones z on z.zone_id = c.zone_id
where c.month_start = date '2026-09-01'
group by z.zone_type
order by z.zone_type
