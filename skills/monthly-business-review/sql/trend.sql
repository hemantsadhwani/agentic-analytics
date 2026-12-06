WITH {{ include: _complete_through.sql }}, {{ include: _period.sql }},
s AS (SELECT substr(OrderDate, 1, 7) AS m, Channel AS channel, SalesAmount FROM FactSales),
base AS (
  SELECT s.m AS month,
         ROUND(SUM(CASE WHEN s.channel = 'Internet' THEN s.SalesAmount ELSE 0 END), 2) AS internet_sales,
         ROUND(SUM(CASE WHEN s.channel = 'Reseller' THEN s.SalesAmount ELSE 0 END), 2) AS reseller_sales
  FROM s JOIN per ON s.m BETWEEN per.year_m AND per.m
  GROUP BY s.m)
SELECT month, internet_sales, reseller_sales,
       CASE WHEN RANK() OVER (ORDER BY internet_sales DESC) = 1 THEN 'highest internet month'
            WHEN RANK() OVER (ORDER BY internet_sales ASC) = 1 THEN 'lowest internet month'
            ELSE '' END AS internet_note,
       CASE WHEN RANK() OVER (ORDER BY reseller_sales DESC) = 1 THEN 'highest reseller month'
            WHEN RANK() OVER (ORDER BY reseller_sales ASC) = 1 THEN 'lowest reseller month'
            ELSE '' END AS reseller_note
FROM base ORDER BY month
