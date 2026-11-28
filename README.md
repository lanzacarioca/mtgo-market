# MTGO Market

[![deploy](https://github.com/lanzacarioca/mtgo-market/actions/workflows/deploy.yml/badge.svg)](https://github.com/lanzacarioca/mtgo-market/actions/workflows/deploy.yml)

Data platform on AWS. **Live:** https://d1vn7uah2f2ufr.cloudfront.net

A serverless data lake that keeps a long-term history of Magic: The Gathering Online card prices and
of what the MTGO Challenges play (demand), and turns it into a daily market page: which staples are
cheap for their year, which are being played more, and a personal wishlist and portfolio (profit/loss).

Everything lives in [`pipeline/`](pipeline/): CloudFormation templates (`infra/`), ingestion Lambdas
(`lambdas/`), Glue jobs (`glue/`), table DDL and gold views (`sql/`), the web app (`web/`), unit tests
(`tests/`) and one-off scripts (`scripts/`). CI/CD in [`.github/workflows/`](.github/workflows/).

## Architecture

```mermaid
flowchart LR
  subgraph sources
    SF[Scryfall bulk]
    MO[mtgo.com Challenges]
    MJ[MTGJSON one-time]
  end
  subgraph daily["Step Functions mtgo-daily (EventBridge Scheduler, 10:00 UTC)"]
    IL[Ingest Lambdas]
    GJ[Glue Python shell jobs]
    BS[build-site Lambda]
  end
  SF & MO --> IL --> SOR[(SOR: raw files, 90 days)]
  MJ -. manual upload .-> SOR
  SOR --> GJ -->|Athena MERGE| SOT[(SOT: Iceberg tables)]
  SOT --> GOLD[[gold: Athena views]] --> BS
  BS -->|market JSON| SITE[S3 site + CloudFront]
  BS -->|personal series| UB[(user bucket)]
  SITE --> WEB[Browser app]
  WEB <-->|Cognito JWT| API[HTTP API + Lambda] <--> DDB[(DynamoDB mtgo-user)]
  WEB -->|presigned upload| UB -->|S3 event| CL[collection Lambda] --> DDB
```

```
sources                    ingestion (Lambda)          SOR (raw, 90 days)         transform (Glue)        SOT (Iceberg, kept)
Scryfall bulk (daily)  ->  mtgo-ingest-scryfall    ->  scryfall/...jsonl.gz   ->  mtgo-load-scryfall   ->  cards, prices
mtgo.com Challenges    ->  mtgo-ingest-challenges  ->  mtgo/challenges/...    ->  mtgo-load-challenges ->  deck_cards
MTGJSON (one-time)     ->  manual upload           ->  mtgjson/...json.gz     ->  mtgo-seed-mtgjson    ->  prices (history seed)

query: Athena (workgroup mtgo) over the Glue Data Catalog databases mtgo_sor / mtgo_sot / mtgo_gold
```

- **SOR** (system of record): files exactly as the source sends them, partitioned by `ingest_date=`.
  A 90-day safety net for reprocessing; a lifecycle rule deletes older files.
- **SOT** (system of truth): Apache Iceberg tables (Parquet + zstd), written with Athena `MERGE`
  from a Parquet staging table, so every load is idempotent. Kept forever.
- **Gold**: Athena views (`pipeline/sql/views/`) recreated from git on every daily run, so the
  business rules are versioned with the code. `build-site` reads them and writes the site's JSON.
- Every resource is defined in CloudFormation and tagged `Project=mtgo`.

## Tables (`mtgo_sot`)

| Table | Grain | Partitioning |
|---|---|---|
| `prices` | one Cardhoarder sell price per printing (CatID) per day | `month(price_date)` |
| `cards` | one row per MTGO printing, current version (SCD type 1) | none |
| `deck_cards` | one row per card of each Challenge deck | `month(event_date)` |

## Gold views (`mtgo_gold`)

| View | Question it answers |
|---|---|
| `prices_enriched` | What did this card cost on each day? |
| `printing_stats` | Is this printing cheap for its year? (12-month range, percentile, 30-day average) |
| `card_cheapest` | Which printing should I buy? (cheapest *tradeable* printing per card) |
| `play_rates` | How much is this card played, per format, and is it trending? |
| `staples` | Which staples are a good buy? (play rates joined with prices) |

## Stacks

| Stack | Template | Contents |
|---|---|---|
| `mtgo-foundation` | `pipeline/infra/foundation.yaml` | SOR, SOT and artifacts buckets, Glue databases, Athena workgroup (1 GB scan cutoff), $1 monthly budget |
| `mtgo-transform` | `pipeline/infra/transform.yaml` | Glue job IAM role (least privilege), Glue Python shell jobs |
| `mtgo-ingestion` | `pipeline/infra/ingestion.yaml` | ingestion Lambdas, their IAM roles and log groups |
| `mtgo-web` | `pipeline/infra/web.yaml` | site bucket (private) + CloudFront (OAC), Cognito user pool (hosted login, PKCE), DynamoDB `mtgo-user` (wishlist, collection, purchase ledger; PITR), upload bucket |
| `mtgo-app` | `pipeline/infra/app.yaml` | user API (API Gateway HTTP API + Cognito JWT authorizer + Lambda), collection upload processing (S3 event via EventBridge), `build-site` (gold views -> site JSON) |
| `mtgo-orchestration` | `pipeline/infra/orchestration.yaml` | Step Functions workflow `mtgo-daily` (both sources in parallel, ingest then transform, with retries) and the EventBridge Scheduler that starts it at 10:00 UTC |
| `mtgo-cicd` | `pipeline/infra/cicd.yaml` | GitHub OIDC provider, the deploy role and the CloudFormation execution role (deployed by hand) |

## CI/CD

GitHub Actions ([`deploy.yml`](.github/workflows/deploy.yml)), with no AWS keys stored anywhere:

- **Pull request**: checks only, without AWS access: `cfn-lint` on every template, Python and
  JavaScript syntax, unit tests (`pipeline/tests/`).
- **Merge to `main`**: the checks again, then the deploy: SQL views and Glue scripts to S3, every
  stack in dependency order (`cloudformation package` + `deploy`; unchanged stacks are skipped),
  the web app and a CloudFront invalidation.
- **Access**: the workflow gets a short-lived token from GitHub's OIDC provider. The role that
  trusts it (`mtgo-github-deploy`) accepts only the `main` branch of this repository and can only
  publish files and run change sets on the `mtgo-*` stacks. The resources themselves are created by
  CloudFormation through a second role (`mtgo-cloudformation-exec`), which nothing else can assume and
  which is denied any change to the CI roles. `main` is protected: changes arrive by pull request.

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
- **Single-table DynamoDB** for the user's data (wishlist, collection, purchase ledger): a handful of
  items per user, read all at once; on-demand capacity costs nothing at this size.
- **FIFO cost basis**: sales consume the oldest copies first; the difference is the realized profit.
- **Staples under 0.25 Tix are left out** of the market page: at that price a card is practically
  free, so it is never a trading opportunity.
- **Static site + JSON over a server**: market data changes once a day, so it is built once a day and
  served from CloudFront; only the personal data goes through an API.

## Still to build

- Monitoring: CloudWatch alarms + SNS when the daily workflow or a function fails.
- Data quality checks before writing to the SOT (nulls, missing days, row counts within range).
- Iceberg table maintenance (`OPTIMIZE` / `VACUUM`) on a schedule.
