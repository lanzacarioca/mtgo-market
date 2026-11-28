-- "Which staples are a good buy?" - cards in at least 5% of a format's decks, with their cheapest
-- printing's price stats. One row per (format, card).
CREATE OR REPLACE VIEW mtgo_gold.staples AS
SELECT
  r.format, r.card_name, r.play_pct, r.play_pct_prev, r.play_change_pts, r.avg_copies,
  c.catid, c.set_code, c.set_name, c.image_url, c.tix, c.change_7d_pct, c.change_30d_pct,
  c.vs_median_pct, c.range_pct, c.sma30, c.sma30_prev, c.pct, c.low_12m, c.median_12m, c.high_12m, c.days
FROM mtgo_gold.play_rates r
LEFT JOIN mtgo_gold.card_cheapest c
  ON c.name = r.card_name OR (c.front_name = r.card_name AND c.name <> c.front_name)
WHERE r.play_pct >= 5
