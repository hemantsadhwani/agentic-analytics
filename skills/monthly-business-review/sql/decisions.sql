WITH {{ include: _complete_through.sql }}, {{ include: _period.sql }},
s AS (
  SELECT substr(OrderDate, 1, 7) AS m, Channel AS channel, SalesAmount, TotalProductCost,
         ProductKey, SalesTerritoryKey FROM FactSales),
cat AS (
  SELECT s.m AS m, s.channel AS channel, pc.EnglishProductCategoryName AS category,
         SUM(s.SalesAmount) AS sales, SUM(s.SalesAmount - s.TotalProductCost) AS margin
  FROM s JOIN DimProduct AS dp ON dp.ProductKey = s.ProductKey
  JOIN DimProductSubcategory AS ps ON ps.ProductSubcategoryKey = dp.ProductSubcategoryKey
  JOIN DimProductCategory AS pc ON pc.ProductCategoryKey = ps.ProductCategoryKey
  GROUP BY s.m, s.channel, pc.EnglishProductCategoryName),
ter AS (
  SELECT s.m AS m, t.SalesTerritoryRegion AS region, SUM(s.SalesAmount) AS sales
  FROM s JOIN DimSalesTerritory AS t ON t.SalesTerritoryKey = s.SalesTerritoryKey
  GROUP BY s.m, t.SalesTerritoryRegion),
flags AS (
  SELECT 'critical' AS severity, c.channel || ' channel, ' || c.category AS area,
         'Sold below cost: gross margin is negative' AS issue,
         ROUND(c.sales, 2) AS sales, ROUND(100.0 * c.margin / c.sales, 1) AS margin_pct,
         NULL AS change_pct, 0 AS threshold
  FROM per JOIN cat AS c ON c.m = per.m WHERE c.margin < 0
  UNION ALL
  SELECT 'warning', c.channel || ' channel, ' || c.category,
         'Gross margin fell more than 3 points on last month',
         ROUND(c.sales, 2), ROUND(100.0 * c.margin / c.sales, 1),
         ROUND(100.0 * c.margin / c.sales - 100.0 * pv.margin / pv.sales, 1), -3
  FROM per JOIN cat AS c ON c.m = per.m
  JOIN cat AS pv ON pv.m = per.prev_m AND pv.channel = c.channel AND pv.category = c.category
  WHERE c.margin >= 0 AND 100.0 * c.margin / c.sales < 100.0 * pv.margin / pv.sales - 3
  UNION ALL
  SELECT 'warning', t.region || ' territory', 'Sales fell more than 10% on last month',
         ROUND(t.sales, 2), NULL, ROUND(100.0 * (t.sales - pv.sales) / pv.sales, 1), -10
  FROM per JOIN ter AS t ON t.m = per.m
  JOIN ter AS pv ON pv.m = per.prev_m AND pv.region = t.region
  WHERE t.sales < 0.9 * pv.sales)
SELECT severity, area, issue, sales, margin_pct, change_pct, threshold FROM flags
ORDER BY CASE severity WHEN 'critical' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END, sales DESC
