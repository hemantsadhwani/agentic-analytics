q AS (
  SELECT date(complete.d, '+1 day', 'start of month',
              '-' || ((CAST(strftime('%m', complete.d, '+1 day') AS INTEGER) - 1) % 3 + 3)
              || ' months') AS start
  FROM complete),
quarters AS (
  SELECT k, start, date(start, '+3 months') AS next_start,
         'Q' || ((CAST(strftime('%m', start) AS INTEGER) + 2) / 3) || ' ' || strftime('%Y', start) AS label
  FROM (SELECT k, date(q.start, '-' || (3 * k) || ' months') AS start
        FROM q, (SELECT 0 AS k UNION ALL SELECT 1 UNION ALL SELECT 2 UNION ALL SELECT 3
                 UNION ALL SELECT 4 UNION ALL SELECT 5 UNION ALL SELECT 6 UNION ALL SELECT 7)))
