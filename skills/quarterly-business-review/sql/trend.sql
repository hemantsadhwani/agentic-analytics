WITH {{ include: _complete_through.sql }}, {{ include: _period.sql }},
base AS (
  SELECT quarters.label AS quarter, quarters.start AS quarter_start,
         {{ metric: total_sales }} AS sales,
         {{ metric: gross_margin_pct }} AS margin_pct
  FROM FactSales JOIN quarters
    ON FactSales.OrderDate >= quarters.start AND FactSales.OrderDate < quarters.next_start
  GROUP BY quarters.k, quarters.label, quarters.start)
SELECT quarter, quarter_start, sales, margin_pct,
       CASE WHEN RANK() OVER (ORDER BY sales DESC) = 1 THEN 'highest sales quarter'
            WHEN RANK() OVER (ORDER BY sales ASC) = 1 THEN 'lowest sales quarter'
            ELSE '' END AS note
FROM base ORDER BY quarter_start
