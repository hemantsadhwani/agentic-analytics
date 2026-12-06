WITH {{ include: _complete_through.sql }}, {{ include: _period.sql }},
t AS (
  SELECT DimSalesTerritory.SalesTerritoryRegion AS territory,
         substr(FactSales.OrderDate, 1, 7) AS m,
         {{ metric: total_sales }} AS sales
  FROM FactSales JOIN per ON substr(FactSales.OrderDate, 1, 7) IN (per.m, per.year_m)
  JOIN DimSalesTerritory ON DimSalesTerritory.SalesTerritoryKey = FactSales.SalesTerritoryKey
  GROUP BY DimSalesTerritory.SalesTerritoryRegion, substr(FactSales.OrderDate, 1, 7)),
base AS (
  SELECT cur.territory AS territory, cur.sales AS sales, ya.sales AS sales_year_ago,
         ROUND(100.0 * (cur.sales - ya.sales) / ya.sales, 1) AS change_pct
  FROM per JOIN t AS cur ON cur.m = per.m
  JOIN t AS ya ON ya.territory = cur.territory AND ya.m = per.year_m)
SELECT territory, sales, sales_year_ago, change_pct,
       TRIM(CASE WHEN RANK() OVER (ORDER BY sales DESC) = 1 THEN 'top sales ' ELSE '' END
            || CASE WHEN RANK() OVER (ORDER BY change_pct DESC) = 1 THEN 'fastest growth'
                    WHEN RANK() OVER (ORDER BY change_pct ASC) = 1 THEN 'slowest growth'
                    ELSE '' END) AS note
FROM base ORDER BY sales DESC
