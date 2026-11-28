-- Dimension: one row per MTGO printing (non-foil), current version only (SCD type 1).
CREATE TABLE IF NOT EXISTS mtgo_sot.cards (
  catid             int        COMMENT 'MTGO CatID: one printing',
  name              string,
  set_code          string,
  set_name          string,
  collector_number  string,
  rarity            string,
  image_url         string     COMMENT 'Scryfall CDN link',
  scryfall_id       string,
  mtgjson_uuid      string,
  updated_at        timestamp  COMMENT 'last time a source changed this row'
)
LOCATION 's3://{sot_bucket}/tables/cards/'
TBLPROPERTIES ('table_type' = 'ICEBERG', 'format' = 'parquet', 'write_compression' = 'zstd')
