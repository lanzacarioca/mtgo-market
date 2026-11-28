-- "Which staples are a good buy?" - cards in at least 5% of a format's decks, with their cheapest
-- printing's price stats. One row per (format, card).
CREATE OR REPLACE VIEW mtgo_gold.staples AS
SELECT
  r.format, r.card_name, r.play_pct, r.play_pct_prev, r.play_change_pts, r.avg_copies,
  c.catid, c.set_code, c.set_name, c.image_url, c.tix, c.change_7d_pct, c.change_30d_pct,
  c.vs_median_pct, c.range_pct, c.sma30, c.sma30_prev, c.pct, c.low_12m, c.median_12m, c.high_12m, c.days
FROM mtgo_gold.play_rates r
-- decklists name double-faced cards by their front face: use it only when no card has the exact name
-- (Scryfall also lists special "X // X" versions, which would duplicate the row)
LEFT JOIN mtgo_gold.card_cheapest e ON e.name = r.card_name
LEFT JOIN (SELECT front_name, min_by(name, tix) AS name FROM mtgo_gold.card_cheapest
           WHERE name <> front_name GROUP BY front_name) f ON f.front_name = r.card_name AND e.name IS NULL
LEFT JOIN mtgo_gold.card_cheapest c ON c.name = coalesce(e.name, f.name)
WHERE r.play_pct >= 5
