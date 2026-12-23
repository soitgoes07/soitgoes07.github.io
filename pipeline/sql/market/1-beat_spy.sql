-- Which stocks returned more than SPY over the whole period?
WITH ends AS (
  SELECT ticker, MIN(date) AS first_day, MAX(date) AS last_day, COUNT(*) - 1 AS days
  FROM prices
  WHERE date BETWEEN '2019-01-01' AND '2025-12-31'
  GROUP BY ticker
),
returns AS (
  SELECT e.ticker,
         POW(b.adj_close / a.adj_close, 252.0 / e.days) - 1 AS annual_return
  FROM ends e
  JOIN prices a ON a.ticker = e.ticker AND a.date = e.first_day
  JOIN prices b ON b.ticker = e.ticker AND b.date = e.last_day
)
SELECT r.ticker AS "Ticker",
       c.company AS "Company",
       ROUND(100 * r.annual_return, 1) AS "Return per year, %",
       ROUND(100 * (r.annual_return - spy.annual_return), 1) AS "Ahead of SPY, points"
FROM returns r
JOIN companies c ON c.ticker = r.ticker
JOIN returns spy ON spy.ticker = 'SPY'
WHERE r.annual_return > spy.annual_return
ORDER BY r.annual_return DESC;
