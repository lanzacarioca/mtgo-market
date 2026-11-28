-- "Which printing should I buy?" - one row per card: its cheapest TRADEABLE printing with a current price.
-- front_name: double-faced cards appear in MTGO decklists by their front face only.
--
-- Untradeable printings: some MTGO CatIDs have a store price (Scryfall/Cardhoarder) but cannot really
-- be bought, e.g. Mystery Booster 2 Wasteland at 0.02 Tix while every other Wasteland costs ~15.
--   1. tradeable: the printing must be in GoatBots' list (mtgo_sot.tradeable_printings). A card with
--      NO printing in that list (e.g. a set released after the last list upload) keeps all of them.
--   2. confirmed: Scryfall must know the printing (set_name is filled by the Scryfall load).
--   3. sane: a printing below 10% of the median of the card's current printings is skipped.
CREATE OR REPLACE VIEW mtgo_gold.card_cheapest AS
WITH cur AS (
  SELECT c.name, c.catid, c.set_code, c.set_name, c.image_url, s.tix, s.last_date, s.change_7d_pct,
         s.change_30d_pct, s.vs_median_pct, s.range_pct, s.sma30, s.sma30_prev, s.pct, s.low_12m, s.median_12m, s.high_12m, s.days,
         t.catid IS NOT NULL AS tradeable
  FROM mtgo_sot.cards c
  JOIN mtgo_gold.printing_stats s ON s.catid = c.catid
  LEFT JOIN mtgo_sot.tradeable_printings t ON t.catid = c.catid
  WHERE s.last_date >= current_date - INTERVAL '3' DAY      -- current prices only
    AND c.set_name IS NOT NULL                              -- confirmed by Scryfall
),
card AS (
  SELECT name, approx_percentile(tix, 0.5) AS median_tix, count(*) AS printings,
         bool_or(tradeable) AS any_tradeable
  FROM cur GROUP BY name
),
ranked AS (
  SELECT cur.*, row_number() OVER (PARTITION BY cur.name ORDER BY cur.tix, cur.days DESC) AS rn
  FROM cur JOIN card m ON m.name = cur.name
  WHERE (cur.tradeable OR NOT m.any_tradeable)
    AND (m.printings = 1 OR cur.tix >= 0.10 * m.median_tix)
)
SELECT
  name, split_part(name, ' // ', 1) AS front_name,
  catid, set_code, set_name, image_url, tix, last_date, change_7d_pct, change_30d_pct, vs_median_pct,
  range_pct, sma30, sma30_prev, pct, low_12m, median_12m, high_12m, days, tradeable
FROM ranked
WHERE rn = 1
