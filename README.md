# MTGO Market

Data platform on AWS

A serverless data lake that keeps a long-term history of Magic: The Gathering Online card prices and
of what the MTGO Challenges play (demand), to find market trends. Work in progress.

Everything lives in [`pipeline/`](pipeline/): CloudFormation templates (`infra/`), ingestion Lambdas
(`lambdas/`), Glue jobs (`glue/`), table DDL and gold views (`sql/`), the web app (`web/`) and one-off scripts (`scripts/`).

## Architecture

```
sources                    ingestion (Lambda)          SOR (raw, 90 days)         transform (Glue)        SOT (Iceberg, kept)
Scryfall bulk (daily)  ->  mtgo-ingest-scryfall    ->  scryfall/...jsonl.gz   ->  mtgo-load-scryfall   ->  cards, prices
mtgo.com Challenges    ->  mtgo-ingest-challenges  ->  mtgo/challenges/...    ->  mtgo-load-challenges ->  deck_cards
MTGJSON (one-time)     ->  manual upload           ->  mtgjson/...json.gz     ->  mtgo-seed-mtgjson    ->  prices (history seed)

query: Athena (workgroup mtgo) over the Glue Data Catalog databases mtgo_sor / mtgo_sot
```

- **SOR** (system of record): files exactly as the source sends them, partitioned by `ingest_date=`.
  A 90-day safety net for reprocessing; a lifecycle rule deletes older files.
- **SOT** (system of truth): Apache Iceberg tables (Parquet + zstd), written with Athena `MERGE`
  from a Parquet staging table, so every load is idempotent. Kept forever.
- Every resource is defined in CloudFormation and tagged `Project=mtgo`.

## Tables (`mtgo_sot`)

| Table | Grain | Partitioning |
|---|---|---|
| `prices` | one Cardhoarder sell price per printing (CatID) per day | `month(price_date)` |
| `cards` | one row per MTGO printing, current version (SCD type 1) | none |
| `deck_cards` | one row per card of each Challenge deck | `month(event_date)` |

## Stacks

| Stack | Template | Contents |
|---|---|---|
| `mtgo-foundation` | `pipeline/infra/foundation.yaml` | SOR, SOT and artifacts buckets, Glue databases, Athena workgroup (1 GB scan cutoff), $1 monthly budget |
| `mtgo-transform` | `pipeline/infra/transform.yaml` | Glue job IAM role (least privilege), Glue Python shell jobs |
| `mtgo-ingestion` | `pipeline/infra/ingestion.yaml` | ingestion Lambdas, their IAM roles and log groups |
| `mtgo-web` | `pipeline/infra/web.yaml` | site bucket (private) + CloudFront (OAC), Cognito user pool (hosted login, PKCE), DynamoDB `mtgo-user` (wishlist, collection, purchase ledger; PITR), upload bucket |
| `mtgo-app` | `pipeline/infra/app.yaml` | user API (API Gateway HTTP API + Cognito JWT authorizer + Lambda), collection upload processing (S3 event via EventBridge), `build-site` (gold views -> site JSON) |
| `mtgo-orchestration` | `pipeline/infra/orchestration.yaml` | Step Functions workflow `mtgo-daily` (both sources in parallel, ingest then transform) and the EventBridge Scheduler that starts it at 10:00 UTC |

## Web app

`pipeline/web/` is a static single-page app served by CloudFront. The **Trader** tab is public market data
(`data/market.json`, built daily by `build-site`); **Wishlist** and **Portfolio** come from the user API
after a Cognito login, so nothing personal is ever written to the site bucket. Collection exports are
uploaded from the browser straight to S3 with a presigned URL; an S3 event reconciles the ledger.

## Design decisions

- **Python shell over Spark** for the Glue jobs: daily volumes are a few MB; 1/16 DPU costs about
  $0.001 per run, Spark would cost ~30x more for no gain.
- **No crawlers**: schemas are known and stable, so tables are created with DDL kept in `pipeline/sql/ddl/`.
- **Foils are left out** of prices and cards.
- **mtgo.com has no results API**: each event page embeds its results as JSON, which is extracted as is.

## Still to build

Monitoring (CloudWatch alarms + SNS), deploy script / CI/CD for the web files, table maintenance (OPTIMIZE / VACUUM), CI/CD (GitHub Actions + OIDC).
