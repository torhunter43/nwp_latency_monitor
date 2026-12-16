# NWP & AI Weather Model Latency Monitor

Automated 24x7 benchmark tracking real-world operational release latency across **ECMWF**, **DWD ICON**, and **NOAA GFS** — comparing **Physics-based NWP vs. AI Weather Models** and **Deterministic vs. Ensemble** configurations from **Upstream Open Data** vs. **Open-Meteo**.

Instead of downloading gigabytes of GRIB2 weather grids, this monitor inspects lightweight server timestamps (`AWS S3` XML metadata, `DWD` directory timestamps, and `Open-Meteo` `static/meta.json`), appends new runs to a compact CSV log ([`data/latency_log.csv`](data/latency_log.csv)), and refreshes summary charts once per day.

---

## System Overview (How It Works)

```mermaid
flowchart LR
    subgraph Sources["1. Data Sources (Metadata Only)"]
        UP["Upstream Primary (NOAA NOMADS + GEFS S3, DWD v1/m, ECMWF S3)"]
        OM["Open-Meteo API (static/meta.json)"]
    end

    subgraph Collector["2. Hourly Collector (:07 UTC)"]
        PY1["check_latency.py (Python Stdlib)"]
        CSV["data/latency_log.csv (Append-Only, Never Deleted)"]
        ST["data/state.json (Latest Run Snapshot)"]
    end

    subgraph Plotter["3. Daily Plotter (09:23 UTC)"]
        PY2["plot_latency.py (Pandas + Matplotlib)"]
        C1["charts/latency_comparison.png (All-Time Median)"]
        C2["charts/latency_trend.png (Rolling 30-Day Window)"]
    end

    UP --> PY1
    OM --> PY1
    PY1 --> CSV
    PY1 --> ST
    CSV --> PY2
    PY2 --> C1
    PY2 --> C2
```

---

## Live Charts

![Latency Comparison](charts/latency_comparison.png)

![30-Day Latency Trend](charts/latency_trend.png)

---

## How to Read the Charts & Metrics

1. **Latency Baseline (`00Z / 06Z / 12Z / 18Z UTC`):**
   - All latency values measure how long after a model's initialization time (`run_init_utc`, e.g. `00:00 UTC`) the forecast data becomes available on the server.
   - To convert UTC to Indochina Time (Bangkok / Vientiane), add **+7 hours** (e.g., `00:00 UTC` = `07:00 ICT`).

2. **Three Bars in `latency_comparison.png`:**
   - **Upstream `+72h` Ready (Light Blue):** Time until the 3-day (`+72h`) forecast step is published by the originating center (critical for short-range flood response).
   - **Upstream Full Run Ready (Dark Blue):** Time until the complete cycle horizon is published (`+120h`/`+180h` for DWD; `+144h`/`+240h` for ECMWF; `+240h` for NOAA).
   - **Open-Meteo API Ready (Orange):** Time until Open-Meteo finishes ingesting, converting to `.om`, and serving the run via `api.open-meteo.com`.

3. **Sample Counts `(up=..., om=...)`:**
   - `up` = number of historical and live cycles captured from Upstream Open Data.
   - `om` = number of cycles captured from Open-Meteo. Because `meta.json` only exposes the *latest* available run at the moment the hourly job runs, `om` accumulates forward over days while `up` can backfill recent cycles still present on S3/DWD.

4. **Append-Only History vs. Rolling Chart Window:**
   - [`data/latency_log.csv`](data/latency_log.csv) is **strictly append/upsert only** — historical rows are never deleted (~`5–7 KB/day`, `< 3 MB/year`).
   - `latency_comparison.png` computes the **cumulative Median** across all logged cycles since day one.
   - `latency_trend.png` displays a **rolling 30-day window** so lines remain readable over time.

---

## Data Files & Column Dictionary

- **Full Time-Series Log:** [`data/latency_log.csv`](data/latency_log.csv) *(viewable as a searchable table on GitHub or downloadable as raw CSV)*
- **Latest Run Snapshot:** [`data/state.json`](data/state.json) *(quick JSON summary of the newest cycle per model)*

| Column | Unit / Format | Meaning |
| :--- | :--- | :--- |
| `model_id` | Text | Unique identifier (e.g., `ecmwf_ifs_det`, `dwd_aicon_det`) |
| `family` | Text | Modeling center (`ECMWF`, `DWD ICON`, `NOAA GFS`) |
| `model_type` | Text | `Physics` or `AI` |
| `mode` | Text | `Deterministic` or `Ensemble` |
| `run_init_utc` | ISO-8601 UTC | Forecast cycle base time (`00Z`, `06Z`, `12Z`, or `18Z`) |
| `upstream_f072_min` | Minutes | Minutes from `run_init_utc` until `+72h` step is ready upstream |
| `upstream_full_horizon_hr` | Hours | Max horizon checked for that cycle (`120`, `144`, `180`, or `240`) |
| `upstream_full_min` | Minutes | Minutes from `run_init_utc` until full cycle is ready upstream |
| `openmeteo_api_min` | Minutes | Minutes from `run_init_utc` until `last_run_availability_time` on Open-Meteo |
| `openmeteo_overhead_min` | Minutes | `openmeteo_api_min - upstream_full_min` (positive = Open-Meteo lags upstream) |

*(Tip: divide minute columns by `60` to convert to hours.)*

---

## Models Tracked (`11` Configurations)

| Family | Physics (Det / Ens) | AI (Det / Ens) | Upstream Open Data Source | Open-Meteo `meta.json` |
| :--- | :--- | :--- | :--- | :--- |
| **ECMWF** | `ecmwf_ifs_det`, `ecmwf_ifs_ens` | `ecmwf_aifs_det`, `ecmwf_aifs_ens` | `ecmwf-forecasts` AWS S3 (`eu-central-1`) | `ecmwf_ifs025`, `ecmwf_ifs025_ensemble`, `ecmwf_aifs025_single`, `ecmwf_aifs025_ensemble` |
| **DWD ICON** | `dwd_icon_det`, `dwd_icon_ens` | `dwd_aicon_det` *(AI Ens not yet published by DWD)* | `opendata.dwd.de` (`/weather/nwp/v1/m/`) | `dwd_icon`, `dwd_icon_eps`, `dwd_aicon_global_native` |
| **NOAA GFS** | `noaa_gfs_det`, `noaa_gefs_ens` | `noaa_aigfs_det`, `noaa_aigefs_ens` | NOAA NOMADS (`GFS`, `AIGFS`, `AIGEFS`) + `noaa-gefs-pds` S3 (`GEFS`) | `ncep_gfs025`, `ncep_gefs025`, `ncep_aigfs025`, `ncep_aigefs025` |

---

## Exact Data Sources & Endpoints (Where Values Are Pulled From)

All timestamps are collected via **metadata-only HTTP/S3 queries** (zero bulk GRIB2 downloads):

1. **ECMWF Upstream (`ecmwf-forecasts` AWS S3 Open Data Mirror, `eu-central-1`):**
   - Endpoint: `https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com/?list-type=2&prefix=...`
   - Reads the S3 `<LastModified>` timestamp on `+72h` and full-horizon (`+144h` for `06z/18z`; `+240h` for `00z/12z`) files across `ifs/0p25/oper`, `ifs/0p25/enfo`, `aifs-single/0p25/oper`, and `aifs-ens/0p25/enfo`. *(Used as ECMWF's official Open Data distribution because `data.ecmwf.int` frequently times out automated checks.)*
2. **DWD ICON & AICON Upstream (`opendata.dwd.de`):**
   - Endpoints under `https://opendata.dwd.de/weather/nwp/v1/m/`:
     - `icon/p/TOT_PREC/r/{run}/s/` (Deterministic ICON)
     - `icon-eps/p/TOT_PREC/r/{run}/e/01/s/` (Ensemble ICON-EPS, member `01`)
     - `aicon/p/TOT_PREC/r/{run}/s/` (Deterministic AI AICON)
   - Reads the UTC file timestamps of `PT072H00M.grib2` and the final step (`>= 120h`) directly from the DWD directory index.
3. **NOAA GFS, AIGFS & AIGEFS Primary Server (`nomads.ncep.noaa.gov`) + GEFS (`noaa-gefs-pds` S3):**
   - **GFS:** `HTTP HEAD` `Last-Modified` on `https://nomads.ncep.noaa.gov/pub/data/nccf/com/gfs/prod/gfs.{YYYYMMDD}/{CC}/atmos/gfs.t{CC}z.pgrb2.0p25.f{072,240}`
   - **AIGFS / AIGEFS:** Directory index timestamps on `https://nomads.ncep.noaa.gov/pub/data/nccf/com/aigfs/prod/...` and `.../aigefs/prod/.../mem000/model/atmos/grib2/` at `f072` and `f240` *(eliminates AWS S3 sync lag)*.
   - **GEFS:** `https://noaa-gefs-pds.s3.amazonaws.com` (`gefs.{YYYYMMDD}/{CC}/atmos/pgrb2sp25/geavg.t{CC}z.pgrb2s.0p25.f{072,240}`) *(used because NOMADS returns `403 Forbidden` on automated GEFS requests)*.
4. **Open-Meteo API (`static/meta.json`):**
   - Endpoint: `https://api.open-meteo.com/data/{domain}/static/meta.json`
   - Reads `last_run_initialisation_time` and `last_run_availability_time` (Unix seconds) for each model domain (`ecmwf_ifs025`, `ecmwf_ifs025_ensemble`, `ecmwf_aifs025_single`, `ecmwf_aifs025_ensemble`, `dwd_icon`, `dwd_icon_eps`, `dwd_aicon_global_native`, `ncep_gfs025`, `ncep_gefs025`, `ncep_aigfs025`, `ncep_aigefs025`).

---

## Automation Schedule & Licensing

- **Hourly Collection ([`.github/workflows/collect_latency.yml`](.github/workflows/collect_latency.yml)):** Runs at `:07` past every hour (`UTC`) using Python stdlib only, upserting `data/latency_log.csv` and `data/state.json`.
- **Daily Chart Refresh ([`.github/workflows/plot_charts.yml`](.github/workflows/plot_charts.yml)):** Runs once daily at `09:23 UTC` (`16:23 ICT`) to regenerate PNGs without bloating Git history.
- **Licensing Note:** Upstream sources follow CC BY 4.0 (ECMWF, DWD) and Public Domain (NOAA AWS Open Data). Open-Meteo Free API / `meta.json` follows CC BY 4.0 for non-commercial research/testing; cite **Upstream** figures for formal commercial reports.
