WITH {{ include: _complete_through.sql }}, {{ include: _period.sql }},
base AS (
  SELECT dp.ModelName AS model,
         {{ metric: total_sales }} AS sales,
         {{ metric: gross_margin_pct }} AS margin_pct
  FROM FactSales JOIN per ON substr(FactSales.OrderDate, 1, 7) = per.m
  JOIN DimProduct AS dp ON dp.ProductKey = FactSales.ProductKey
  GROUP BY dp.ModelName ORDER BY sales DESC LIMIT 5)
SELECT model, sales, margin_pct,
       CASE WHEN RANK() OVER (ORDER BY margin_pct ASC) = 1 THEN 'lowest margin of the five'
            WHEN RANK() OVER (ORDER BY margin_pct DESC) = 1 THEN 'highest margin of the five'
            ELSE '' END AS note
FROM base ORDER BY sales DESC
