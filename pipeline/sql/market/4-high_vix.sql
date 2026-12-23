-- How did SPY do in the week after VIX ended a week high, compared with low?
WITH spy AS (
  SELECT date, adj_close,
         ROW_NUMBER() OVER (PARTITION BY DATE(date, 'weekday 5') ORDER BY date DESC) AS from_end
  FROM prices
  WHERE ticker = 'SPY' AND date BETWEEN '2019-01-01' AND '2025-12-31'
),
week_ends AS (
  SELECT date, LEAD(adj_close) OVER (ORDER BY date) / adj_close - 1 AS next_week
  FROM spy
  WHERE from_end = 1
),
thirds AS (
  SELECT v.value AS vix, w.next_week, NTILE(3) OVER (ORDER BY v.value, w.date) AS third
  FROM week_ends w
  JOIN macro v ON v.series_id = 'VIXCLS' AND v.date = w.date
  WHERE w.next_week IS NOT NULL
)
SELECT CASE third WHEN 1 THEN 'Calmest third' WHEN 2 THEN 'Middle third'
                  ELSE 'Highest third' END AS "Weeks by VIX",
       COUNT(*) AS "Weeks",
       ROUND(MIN(vix), 1) || ' to ' || ROUND(MAX(vix), 1) AS "VIX range",
       ROUND(100 * AVG(next_week), 2) AS "SPY's average next week, %",
       ROUND(100.0 * SUM(next_week > 0) / COUNT(*), 0) AS "Weeks SPY rose, %"
FROM thirds
GROUP BY third
ORDER BY third;
