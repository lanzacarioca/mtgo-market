-- "Which printing should I buy?" - one row per card: its cheapest printing with a current price.
-- front_name: double-faced cards appear in MTGO decklists by their front face only.
CREATE OR REPLACE VIEW mtgo_gold.card_cheapest AS
WITH ranked AS (
  SELECT
    c.name, c.catid, c.set_code, c.set_name, c.image_url, s.tix, s.last_date, s.change_7d_pct,
    s.change_30d_pct, s.vs_median_pct, s.range_pct, s.sma30, s.low_12m, s.median_12m, s.high_12m, s.days,
    row_number() OVER (PARTITION BY c.name ORDER BY s.tix, s.days DESC) AS rn
  FROM mtgo_sot.cards c
  JOIN mtgo_gold.printing_stats s ON s.catid = c.catid
  WHERE s.last_date >= current_date - INTERVAL '3' DAY      -- current prices only
)
SELECT
  name, split_part(name, ' // ', 1) AS front_name,
  catid, set_code, set_name, image_url, tix, last_date, change_7d_pct, change_30d_pct, vs_median_pct,
  range_pct, sma30, low_12m, median_12m, high_12m, days
FROM ranked
WHERE rn = 1
