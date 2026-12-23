-- Where did dividends matter most to the ending value?
WITH ends AS (
  SELECT ticker, MIN(date) AS first_day, MAX(date) AS last_day
  FROM prices
  WHERE date BETWEEN '2019-01-01' AND '2025-12-31'
  GROUP BY ticker
),
growth AS (
  SELECT e.ticker,
         b.close / a.close - 1 AS price_only,
         b.adj_close / a.adj_close - 1 AS with_dividends
  FROM ends e
  JOIN prices a ON a.ticker = e.ticker AND a.date = e.first_day
  JOIN prices b ON b.ticker = e.ticker AND b.date = e.last_day
)
SELECT g.ticker AS "Ticker",
       c.company AS "Company",
       ROUND(100 * g.price_only, 1) AS "Price change, %",
       ROUND(100 * g.with_dividends, 1) AS "With dividends, %",
       ROUND(100 * ((1 + g.with_dividends) / (1 + g.price_only) - 1), 1)
         AS "Extra ending value, %"
FROM growth g
JOIN companies c ON c.ticker = g.ticker
WHERE g.ticker <> 'SPY'
ORDER BY (1 + g.with_dividends) / (1 + g.price_only) DESC
LIMIT 10;
