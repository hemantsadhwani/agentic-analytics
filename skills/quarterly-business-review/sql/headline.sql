WITH {{ include: _complete_through.sql }}, {{ include: _period.sql }},
agg AS (
  SELECT quarters.k AS k,
         {{ metric: total_sales }} AS sales,
         {{ metric: gross_margin_pct }} AS margin_pct,
         {{ metric: total_orders }} AS orders
  FROM FactSales JOIN quarters
    ON FactSales.OrderDate >= quarters.start AND FactSales.OrderDate < quarters.next_start
  WHERE quarters.k IN (0, 1, 4)
  GROUP BY quarters.k)
SELECT cq.label AS period, cq.start AS quarter_start, pq.label AS prior_period,
       yq.label AS year_ago_period, yq.start AS year_ago_start,
       c.sales AS sales,
       ROUND(100.0 * (c.sales - pr.sales) / pr.sales, 1) AS sales_vs_prior_pct,
       ROUND(100.0 * (c.sales - y.sales) / y.sales, 1) AS sales_vs_year_pct,
       c.margin_pct AS margin_pct,
       ROUND(c.margin_pct - pr.margin_pct, 1) AS margin_vs_prior_pts,
       ROUND(c.margin_pct - y.margin_pct, 1) AS margin_vs_year_pts,
       c.orders AS orders,
       ROUND(100.0 * (c.orders - pr.orders) / pr.orders, 1) AS orders_vs_prior_pct,
       ROUND(100.0 * (c.orders - y.orders) / y.orders, 1) AS orders_vs_year_pct
FROM agg AS c JOIN agg AS pr ON pr.k = 1 JOIN agg AS y ON y.k = 4
JOIN quarters AS cq ON cq.k = 0 JOIN quarters AS pq ON pq.k = 1 JOIN quarters AS yq ON yq.k = 4
WHERE c.k = 0
