WITH {{ include: _complete_through.sql }}, {{ include: _period.sql }},
t AS (
  SELECT DimSalesTerritory.SalesTerritoryRegion AS territory, quarters.k AS k,
         {{ metric: total_sales }} AS sales
  FROM FactSales JOIN quarters
    ON FactSales.OrderDate >= quarters.start AND FactSales.OrderDate < quarters.next_start
  JOIN DimSalesTerritory ON DimSalesTerritory.SalesTerritoryKey = FactSales.SalesTerritoryKey
  WHERE quarters.k IN (0, 4)
  GROUP BY DimSalesTerritory.SalesTerritoryRegion, quarters.k),
base AS (
  SELECT cur.territory AS territory, cur.sales AS sales, ya.sales AS sales_year_ago,
         ROUND(100.0 * (cur.sales - ya.sales) / ya.sales, 1) AS change_pct
  FROM t AS cur LEFT JOIN t AS ya ON ya.territory = cur.territory AND ya.k = 4
  WHERE cur.k = 0)
SELECT territory, sales, sales_year_ago, change_pct,
       TRIM(CASE WHEN RANK() OVER (ORDER BY sales DESC) = 1 THEN 'top sales ' ELSE '' END
            || CASE WHEN RANK() OVER (ORDER BY change_pct DESC) = 1 THEN 'fastest growth'
                    WHEN RANK() OVER (ORDER BY change_pct ASC) = 1 THEN 'slowest growth'
                    ELSE '' END) AS note
FROM base ORDER BY sales DESC
