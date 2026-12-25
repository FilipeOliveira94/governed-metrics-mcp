-- Total carbon stock by state, November 2026. Zones without both measures are NULL.
select z.uf, sum(c.total_carbon_stock_mg) as total_carbon_stock
from iceberg_readonly.bioguardia_restoration.mart_bioguardia_carbon_stock c
join iceberg_readonly.bioguardia_shared.dim_bioguardia_zones z on z.zone_id = c.zone_id
where c.month_start = date '2026-11-01'
group by z.uf
order by z.uf
