WITH {{ include: _complete_through.sql }}, {{ include: _period.sql }},
agg AS (
  SELECT substr(FactSales.OrderDate, 1, 7) AS m,
         {{ metric: total_sales }} AS sales,
         {{ metric: gross_margin_pct }} AS margin_pct,
         {{ metric: total_orders }} AS orders,
         ROUND(100.0 * SUM(CASE WHEN FactSales.Channel = 'Internet' THEN FactSales.SalesAmount ELSE 0 END)
               / SUM(FactSales.SalesAmount), 1) AS internet_share_pct
  FROM FactSales GROUP BY substr(FactSales.OrderDate, 1, 7))
SELECT per.m AS month, c.sales AS sales,
       ROUND(100.0 * (c.sales - pr.sales) / pr.sales, 1) AS sales_vs_prior_pct,
       ROUND(100.0 * (c.sales - y.sales) / y.sales, 1) AS sales_vs_year_pct,
       c.margin_pct AS margin_pct,
       ROUND(c.margin_pct - pr.margin_pct, 1) AS margin_vs_prior_pts,
       ROUND(c.margin_pct - y.margin_pct, 1) AS margin_vs_year_pts,
       c.orders AS orders,
       ROUND(100.0 * (c.orders - pr.orders) / pr.orders, 1) AS orders_vs_prior_pct,
       ROUND(100.0 * (c.orders - y.orders) / y.orders, 1) AS orders_vs_year_pct,
       c.internet_share_pct AS internet_share_pct,
       ROUND(c.internet_share_pct - pr.internet_share_pct, 1) AS internet_share_vs_prior_pts,
       ROUND(c.internet_share_pct - y.internet_share_pct, 1) AS internet_share_vs_year_pts
FROM per JOIN agg AS c ON c.m = per.m JOIN agg AS pr ON pr.m = per.prev_m
JOIN agg AS y ON y.m = per.year_m
