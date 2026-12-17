# Data

The project combines public datasets with a simulation layer. Anything simulated is labelled as
such here, in the code and in any write-up of results.

## Public datasets

Listed in `configs/datasets.yaml`; download with `make data-download`. Raw files go to
`data/raw/<key>/` with a `MANIFEST.json` (file sizes and SHA-256). Data files are never committed.

Public datasets download over HTTPS **without a Kaggle account**. Credentials are only needed for
the competition, which `make data-download` skips unless `BACKBONE_MODE=kaggle_ltv`.

| Key | Kaggle reference | Used for | Checked (2026-12-11) | Licence / terms |
| --- | --- | --- | --- | --- |
| `kaggle_ltv` | competition `mobile-game-ltv-forecasting-challenge` | Optional backbone, only with `BACKBONE_MODE=kaggle_ltv` | Page exists; Rules tab needs a login and was **not read** | **Unknown. Not used.** |
| `cookie_cats` | dataset `yufengsui/mobile-games-ab-testing` | Real A/B test (gate 30 vs 40, D1/D7 retention) for experiment cards | Yes, downloaded | Kaggle shows **Unknown** |
| `play_store_reviews` | dataset `lava18/google-play-store-apps` | Real review text for review clustering | Yes, downloaded | Kaggle metadata: **CC BY-SA 4.0**; bundled `license.txt`: CC BY 3.0 |

### What the downloaded files contain

- `cookie_cats/cookie_cats.csv`: 90,189 players. Columns `userid`, `version` (`gate_30`,
  `gate_40`), `sum_gamerounds`, `retention_1`, `retention_7` (`TRUE`/`FALSE`).
  D1 44.82% vs 44.23%, D7 19.02% vs 18.20% (gate_30 vs gate_40).
- `play_store/googleplaystore.csv`: 10,841 apps with category, rating, installs, version.
- `play_store/googleplaystore_user_reviews.csv`: 64,295 rows; 37,427 have review text (English,
  column `Translated_Review`) with a sentiment label. 6,678 of them belong to 93 apps in the
  `GAME` category. Scraped in 2018.

### How the terms are applied

- **Raw files are never committed or redistributed**, whatever the licence; everyone downloads
  them from Kaggle.
- `cookie_cats`: no licence stated, so treat it as all rights reserved. Publish only aggregate
  figures (retention per variant), with a link to the Kaggle page.
- `play_store_reviews`: the two notices disagree, so follow the stricter one (CC BY-SA 4.0).
  Credit the Kaggle dataset wherever review text or anything derived from it appears, and
  release any derived dataset (for example exported review clusters) under CC BY-SA 4.0.
- `kaggle_ltv`: before switching `BACKBONE_MODE`, log in, read and accept the Rules, record the
  terms in this table and confirm the fields assumed in `configs/datasets.yaml`. Competition
  data is often limited to the competition itself; if so, keep `synthetic`.

## Backbone mode

`BACKBONE_MODE` in `.env` selects where player-level events come from:

- `synthetic` (default): every player event is generated from the simulation config. Always
  allowed; the fallback if a licence rules out the Kaggle data.
- `kaggle_ltv`: real player events from the competition data, mapped onto three simulated apps.
  Only after the terms above are confirmed.

**Decision (2026-12-11): `synthetic`.** The competition terms could not be read without a login,
and the project must stay runnable and publishable by anyone who clones it. `kaggle_ltv` remains
an optional mode; the pipeline must not depend on it.

## Simulated layers

`make data` downloads the public datasets, then `adinsight sim run` generates every other source
into `data/raw/sim/` from `configs/simulation.yaml` and `configs/anomalies.yaml`. The same seed
always gives byte-identical files (checked through `MANIFEST.json`). **All publisher numbers
(installs, revenue, costs, versions, campaigns) are invented**; the three apps, their ids and the
`ca-app-pub-0000000000000001` publisher id do not exist.

| Source (in `data/raw/sim/`) | Shape it imitates | Real data inside |
| --- | --- | --- |
| `firebase/<app>/events_YYYYMMDD.parquet` | GA4 / Firebase BigQuery export: `event_params` key/value structs, `user_first_touch_timestamp`, `app_info`, `geo`, `traffic_source` | None |
| `admob/network_report.parquet`, `mediation_report.parquet` | AdMob API report rows (`DATE`, `AD_UNIT`, `ESTIMATED_EARNINGS` in micros...), three snapshots per day (D+1..D+3) | None |
| `ua/mmp_installs.parquet`, `google_ads_spend.parquet` | AppsFlyer-like install log; Google Ads report (`metrics_cost_micros`) | None |
| `ops/app_releases.parquet`, `ops/change_log.parquet` | Release pipeline export and a team change log, including routine changes that explain nothing | None |
| `crash/crash_daily.parquet` | Crash-free users rate per version and day | None |
| `play/reviews.parquet` | Store reviews per app, version and day | **Review text** sampled from `play_store_reviews` (CC BY-SA 4.0; `source_app` and `source_dataset` keep the attribution). Dates, ratings and apps are simulated. Without the dataset, a few built-in template sentences are used |
| `exp/experiment_results.parquet` | A/B test results per variant | **EXP-007** is the real Cookie Cats test, aggregated (D1/D7 per variant); the other experiments are simulated |
| `ref/*.parquet` | Hand-kept reference lists (apps, ad units, campaigns, countries, calendar events) | Holiday dates are real |

How the world is generated (one random stream per step, numpy, 24 s for 120 days):

1. Installs per day x country x campaign (Poisson), after 180 warm-up days that are simulated but
   not written, so the data starts with returning users like a live app.
2. Activity per user and day from a retention curve `d1 * d^-decay * exp(-(d-1)/120)`; sessions.
3. App version from the release calendar and a logistic adoption curve.
4. Ad requests per session and format, matched requests, a split across ad sources, impressions,
   clicks, and a log-normal price for every impression (micro-USD integers, so every total adds
   up exactly). AdMob reports are aggregated from these impressions, which is why they reconcile
   with Firebase `ad_impression.value` (0.02% apart, plus small per-row report noise).
5. The 40 labelled anomalies change the parameters of steps 1-4 inside their window and scope
   (see `src/adinsight/sim/effects.py`), so each one leaves consistent traces across every table.

## Labelled anomalies (ground truth)

`configs/anomalies.yaml` lists 40 injected events with their cause, scope, the documents that
explain them and the metrics they should move: 34 business anomalies (broken SDK release, ad
source losing bids, traffic shifted to low-tier countries, floor too high, limited ad serving,
more interstitials, CPI increase) and 6 controls the copilot must not report as incidents
(holidays and budget flush, late data). `split` keeps 12 for development and 28 for the final
evaluation. `make anomalies` checks that each business anomaly is visible in the warehouse
(|z| >= 3 against the 28 days before); seeds 42, 7 and 2026 all pass 34/34.
