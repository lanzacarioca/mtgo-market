-- Reference table: the MTGO printings (non-foil) that GoatBots, a trading bot, buys and sells.
-- Some CatIDs have a store price on Scryfall/Cardhoarder but cannot really be traded; a printing
-- missing from this list is not recommended. Loaded from GoatBots' card-definitions file, which the
-- user downloads by hand from goatbots.com (their robots.txt forbids automated downloads).
CREATE TABLE IF NOT EXISTS mtgo_sot.tradeable_printings (
  catid       int,
  name        string,
  set_code    string,
  rarity      string,
  first_seen  date    COMMENT 'ingest_date of the first file that listed it',
  last_seen   date    COMMENT 'ingest_date of the latest file that listed it'
)
LOCATION 's3://{sot_bucket}/tables/tradeable_printings/'
TBLPROPERTIES ('table_type' = 'ICEBERG', 'format' = 'parquet', 'write_compression' = 'zstd')
