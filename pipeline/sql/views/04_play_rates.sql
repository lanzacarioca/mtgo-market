-- "How much is this card played?" - per format and card: % of the Challenge decks that play it in the
-- last 30 days, the 30 days before (trend) and the average copies among the decks that play it.
CREATE OR REPLACE VIEW mtgo_gold.play_rates AS
WITH dc AS (
  SELECT format, card_name, event_slug, deck_no, main_qty + side_qty AS copies,
         CASE WHEN event_date > current_date - INTERVAL '30' DAY THEN 'now' ELSE 'prev' END AS win
  FROM mtgo_sot.deck_cards
  WHERE event_date > current_date - INTERVAL '60' DAY
),
decks AS (
  SELECT format, win, count(DISTINCT event_slug || '#' || cast(deck_no AS varchar)) AS n
  FROM dc GROUP BY format, win
),
cards AS (
  SELECT format, win, card_name, count(*) AS decks_playing, avg(copies) AS avg_copies
  FROM dc GROUP BY format, win, card_name
)
SELECT
  c.format, c.card_name,
  round(100.0 * c.decks_playing / d.n, 2)                                   AS play_pct,
  round(100.0 * coalesce(p.decks_playing, 0) / nullif(pd.n, 0), 2)         AS play_pct_prev,
  round(100.0 * c.decks_playing / d.n - 100.0 * coalesce(p.decks_playing, 0) / nullif(pd.n, 0), 2) AS play_change_pts,
  round(c.avg_copies, 2)                                                    AS avg_copies,
  c.decks_playing, d.n                                                      AS decks_in_format
FROM cards c
JOIN decks d  ON d.format = c.format AND d.win = 'now'
LEFT JOIN cards p  ON p.format = c.format AND p.card_name = c.card_name AND p.win = 'prev'
LEFT JOIN decks pd ON pd.format = c.format AND pd.win = 'prev'
WHERE c.win = 'now'
  AND c.card_name NOT IN ('Plains', 'Island', 'Swamp', 'Mountain', 'Forest', 'Wastes',
                          'Snow-Covered Plains', 'Snow-Covered Island', 'Snow-Covered Swamp',
                          'Snow-Covered Mountain', 'Snow-Covered Forest')
