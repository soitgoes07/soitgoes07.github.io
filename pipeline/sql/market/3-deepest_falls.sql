-- Which stocks fell furthest from a peak, and how long did they take to get back?
WITH peaks AS (
  SELECT ticker, date, adj_close,
         MAX(adj_close) OVER (PARTITION BY ticker ORDER BY date) AS peak
  FROM prices
  WHERE date BETWEEN '2019-01-01' AND '2025-12-31' AND ticker <> 'SPY'
),
ranked AS (
  SELECT ticker, date AS low_day, peak, adj_close / peak - 1 AS fall,
         ROW_NUMBER() OVER (PARTITION BY ticker ORDER BY adj_close / peak) AS depth
  FROM peaks
),
deepest AS (
  SELECT * FROM ranked WHERE depth = 1 ORDER BY fall LIMIT 10
)
SELECT d.ticker AS "Ticker",
       c.company AS "Company",
       ROUND(100 * d.fall, 1) AS "Deepest fall, %",
       d.low_day AS "Lowest day",
       COALESCE(MIN(p.date), 'Not by the end of 2025') AS "Back to its old peak"
FROM deepest d
JOIN companies c ON c.ticker = d.ticker
LEFT JOIN prices p ON p.ticker = d.ticker AND p.date > d.low_day
                  AND p.date <= '2025-12-31' AND p.adj_close >= d.peak
GROUP BY d.ticker
ORDER BY d.fall;
