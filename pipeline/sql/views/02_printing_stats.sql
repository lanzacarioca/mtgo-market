-- "Is this printing cheap for its year?" - one row per printing: today's price against its last 12 months.
-- range_pct: where today sits between the 12-month low (0) and high (100), like a 52-week range.
CREATE OR REPLACE VIEW mtgo_gold.printing_stats AS
WITH w AS (
  SELECT catid, price_date, tix
  FROM mtgo_sot.prices
  WHERE price_date > current_date - INTERVAL '365' DAY
),
s AS (
  SELECT
    catid,
    max(price_date)                                                         AS last_date,
    max_by(tix, price_date)                                                 AS tix,
    max_by(tix, price_date) FILTER (WHERE price_date <= current_date - INTERVAL '7' DAY)  AS tix_7d_ago,
    max_by(tix, price_date) FILTER (WHERE price_date <= current_date - INTERVAL '30' DAY) AS tix_30d_ago,
    avg(tix) FILTER (WHERE price_date > current_date - INTERVAL '30' DAY)  AS sma30,
    min(tix)                                                                AS low_12m,
    approx_percentile(tix, 0.5)                                             AS median_12m,
    max(tix)                                                                AS high_12m,
    count(*)                                                                AS days
  FROM w
  GROUP BY catid
)
SELECT
  s.*,
  round(100 * (tix / nullif(tix_7d_ago, 0) - 1), 1)                        AS change_7d_pct,
  round(100 * (tix / nullif(tix_30d_ago, 0) - 1), 1)                       AS change_30d_pct,
  round(100 * (tix / nullif(median_12m, 0) - 1), 1)                        AS vs_median_pct,
  round(100 * (tix - low_12m) / nullif(high_12m - low_12m, 0), 1)          AS range_pct
FROM s
