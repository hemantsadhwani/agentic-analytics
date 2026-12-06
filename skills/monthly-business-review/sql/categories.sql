WITH {{ include: _complete_through.sql }}, {{ include: _period.sql }},
base AS (
  SELECT pc.EnglishProductCategoryName AS category,
         {{ metric: total_sales }} AS sales,
         {{ metric: gross_margin_pct }} AS margin_pct
  FROM FactSales JOIN per ON substr(FactSales.OrderDate, 1, 7) = per.m
  JOIN DimProduct AS dp ON dp.ProductKey = FactSales.ProductKey
  JOIN DimProductSubcategory AS ps ON ps.ProductSubcategoryKey = dp.ProductSubcategoryKey
  JOIN DimProductCategory AS pc ON pc.ProductCategoryKey = ps.ProductCategoryKey
  GROUP BY pc.EnglishProductCategoryName)
SELECT category, sales, margin_pct,
       TRIM(CASE WHEN RANK() OVER (ORDER BY sales DESC) = 1 THEN 'most sales ' ELSE '' END
            || CASE WHEN RANK() OVER (ORDER BY margin_pct ASC) = 1 THEN 'lowest margin'
                    WHEN RANK() OVER (ORDER BY margin_pct DESC) = 1 THEN 'highest margin'
                    ELSE '' END) AS note
FROM base ORDER BY sales DESC
