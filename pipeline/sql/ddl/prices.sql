-- Fact table: one MTGO price per printing, store and day. Grows every day; kept forever.
-- Iceberg: ACID MERGE (idempotent loads), compaction (OPTIMIZE) and hidden partitioning by month.
CREATE TABLE IF NOT EXISTS mtgo_sot.prices (
  price_date  date    COMMENT 'day of the price',
  catid       int     COMMENT 'MTGO CatID: one printing',
  store       string  COMMENT 'who sells at this price (cardhoarder)',
  tix         double  COMMENT 'sell price in Tix',
  origin      string  COMMENT 'source the row came from: mtgjson (history seed) or scryfall (daily)',
  ingest_date date    COMMENT 'SOR partition that produced the row (lineage)'
)
PARTITIONED BY (month(price_date))
LOCATION 's3://{sot_bucket}/tables/prices/'
TBLPROPERTIES ('table_type' = 'ICEBERG', 'format' = 'parquet', 'write_compression' = 'zstd')
