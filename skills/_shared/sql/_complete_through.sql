complete AS (
  SELECT MIN(last_day) AS d FROM (
    SELECT MAX(FactSales.OrderDate) AS last_day FROM FactSales GROUP BY FactSales.Channel))
