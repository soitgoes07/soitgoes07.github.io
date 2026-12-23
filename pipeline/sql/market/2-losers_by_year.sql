-- How many of the stocks lost money in each year, and what did SPY do?
WITH days AS (
  SELECT ticker, date, adj_close, SUBSTR(date, 1, 4) AS year,
         ROW_NUMBER() OVER (PARTITION BY ticker, SUBSTR(date, 1, 4) ORDER BY date DESC) AS from_end,
         FIRST_VALUE(adj_close) OVER (PARTITION BY ticker ORDER BY date) AS first_close
  FROM prices
  WHERE date BETWEEN '2019-01-01' AND '2025-12-31'
),
yearly AS (
  SELECT ticker, year,
         adj_close / COALESCE(LAG(adj_close) OVER (PARTITION BY ticker ORDER BY year),
                              first_close) - 1 AS year_return
  FROM days
  WHERE from_end = 1
)
SELECT CAST(year AS INTEGER) AS "Year",
       SUM(ticker <> 'SPY' AND year_return < 0) AS "Stocks that lost money",
       SUM(ticker <> 'SPY') AS "Stocks",
       ROUND(100 * MAX(CASE WHEN ticker = 'SPY' THEN year_return END), 1) AS "SPY return, %"
FROM yearly
GROUP BY year
ORDER BY year;
