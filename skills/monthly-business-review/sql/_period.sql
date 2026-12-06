p AS (SELECT substr(complete.d, 1, 7) AS m FROM complete),
per AS (
  SELECT m,
         substr(date(m || '-01', '-1 month'), 1, 7) AS prev_m,
         substr(date(m || '-01', '-1 year'), 1, 7) AS year_m
  FROM p)
