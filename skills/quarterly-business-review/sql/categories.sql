WITH {{ include: _complete_through.sql }}, {{ include: _period.sql }},
c AS (
  SELECT pc.EnglishProductCategoryName AS category, quarters.k AS k,
         {{ metric: total_sales }} AS sales,
         {{ metric: gross_margin_pct }} AS margin_pct
  FROM FactSales JOIN quarters
    ON FactSales.OrderDate >= quarters.start AND FactSales.OrderDate < quarters.next_start
  JOIN DimProduct AS dp ON dp.ProductKey = FactSales.ProductKey
  JOIN DimProductSubcategory AS ps ON ps.ProductSubcategoryKey = dp.ProductSubcategoryKey
  JOIN DimProductCategory AS pc ON pc.ProductCategoryKey = ps.ProductCategoryKey
  WHERE quarters.k IN (0, 4)
  GROUP BY pc.EnglishProductCategoryName, quarters.k),
base AS (
  SELECT cur.category AS category, cur.sales AS sales, ya.sales AS sales_year_ago,
         ROUND(100.0 * (cur.sales - ya.sales) / ya.sales, 1) AS change_pct,
         cur.margin_pct AS margin_pct
  FROM c AS cur LEFT JOIN c AS ya ON ya.category = cur.category AND ya.k = 4
  WHERE cur.k = 0)
SELECT category, sales, sales_year_ago, change_pct, margin_pct,
       TRIM(CASE WHEN RANK() OVER (ORDER BY sales DESC) = 1 THEN 'most sales ' ELSE '' END
            || CASE WHEN RANK() OVER (ORDER BY change_pct DESC) = 1 THEN 'fastest growth'
                    WHEN RANK() OVER (ORDER BY change_pct ASC) = 1 THEN 'slowest growth'
                    ELSE '' END) AS note
FROM base ORDER BY sales DESC
