# NWP & AI Weather Model Latency Monitor

Automated 24x7 benchmark tracking real-world release latency across **ECMWF**, **DWD ICON**, and **NOAA GFS** — comparing **Physics vs. AI** and **Deterministic vs. Ensemble** models from **Upstream Open Data** vs. **Open-Meteo**, storing only lightweight CSV metadata logs (`data/latency_log.csv`) and daily PNG summary charts (`charts/`).

---

## Live Charts

![Latency Comparison](charts/latency_comparison.png)

![30-Day Latency Trend](charts/latency_trend.png)

---

## Models Tracked (`11` Configurations)

| Family | Physics (Det / Ens) | AI (Det / Ens) | Upstream Open Data Source | Open-Meteo `meta.json` |
| :--- | :--- | :--- | :--- | :--- |
| **ECMWF** | `ecmwf_ifs_det`, `ecmwf_ifs_ens` | `ecmwf_aifs_det`, `ecmwf_aifs_ens` | `ecmwf-forecasts` AWS S3 (`eu-central-1`) | `ecmwf_ifs025`, `ecmwf_ifs025_ensemble`, `ecmwf_aifs025_single`, `ecmwf_aifs025_ensemble` |
| **DWD ICON** | `dwd_icon_det`, `dwd_icon_ens` | `dwd_aicon_det` *(AI Ens not yet published by DWD)* | `opendata.dwd.de` (`/weather/nwp/v1/m/`) | `dwd_icon`, `dwd_icon_eps`, `dwd_aicon_global_native` |
| **NOAA GFS** | `noaa_gfs_det`, `noaa_gefs_ens` | `noaa_aigfs_det`, `noaa_aigefs_ens` | NOAA AWS Open Data (`noaa-gfs-bdp-pds`, `noaa-gefs-pds`, `noaa-nws-graphcastgfs-pds`) | `ncep_gfs025`, `ncep_gefs025`, `ncep_aigfs025`, `ncep_aigefs025` |

> **Licensing Note:** Upstream sources follow CC BY 4.0 (ECMWF, DWD) and Public Domain (NOAA AWS Open Data). Open-Meteo Free API / `meta.json` follows CC BY 4.0 for non-commercial research/testing; cite **Upstream** figures for formal commercial reports.

---

## How to Deploy on Your Existing GitHub Account

1. Create a new repository on your existing GitHub account (recommended: **Public** for unlimited free Actions minutes, since no coordinates or proprietary company data are stored — only public model release timestamps).
2. Upload/push all contents of this folder (`projects/05_nwp_latency_monitor/` -> root of the new GitHub repo). **Do NOT run `git init` in the parent Google Drive workspace.**
3. Open **Settings -> Actions -> General -> Workflow permissions** and verify **Read and write permissions** is enabled (the workflows also declare `permissions: contents: write`).
4. Go to **Actions**:
   - Run **Collect NWP Latency** once manually (`workflow_dispatch`, optional `lookback_hours=48`) to verify `data/latency_log.csv`.
   - Run **Plot NWP Latency Charts** once manually to populate `charts/*.png`.
   - After that, GitHub runs collection hourly (`:07 UTC`) and refreshes charts daily (`09:23 UTC`) automatically while your PC is off.
