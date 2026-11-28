-- Fact table: every card of every deck in the MTGO Challenges (one row per deck x card).
-- Play rates and staples are computed from it (see pipeline/sql/views).
CREATE TABLE IF NOT EXISTS mtgo_sot.deck_cards (
  event_date  date    COMMENT 'day of the Challenge',
  format      string  COMMENT 'modern, standard, pauper, legacy, pioneer, vintage',
  event_slug  string  COMMENT 'mtgo.com event id, e.g. legacy-challenge-32-2026-11-2512859847',
  deck_no     int     COMMENT 'deck position inside the event file',
  card_name   string,
  main_qty    int,
  side_qty    int,
  origin      string  COMMENT 'mtgo (event JSON as published) or local_backfill (first load)',
  ingest_date date    COMMENT 'SOR partition that produced the row (lineage)'
)
PARTITIONED BY (month(event_date))
LOCATION 's3://{sot_bucket}/tables/deck_cards/'
TBLPROPERTIES ('table_type' = 'ICEBERG', 'format' = 'parquet', 'write_compression' = 'zstd')
