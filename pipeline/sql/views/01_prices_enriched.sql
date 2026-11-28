-- "What did this card cost on each day?" - prices with the printing's name, set and image.
CREATE OR REPLACE VIEW mtgo_gold.prices_enriched AS
SELECT p.price_date, p.catid, c.name, c.set_code, c.set_name, c.rarity, c.image_url, p.tix, p.origin
FROM mtgo_sot.prices p
JOIN mtgo_sot.cards c ON c.catid = p.catid
