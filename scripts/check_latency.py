"""Monitor operational NWP release latency across Upstream Open Data and Open-Meteo.

Tracks 3 global modeling centers (ECMWF, DWD ICON, NOAA GFS) across Physics vs. AI
and Deterministic vs. Ensemble configurations using lightweight HTTP/S3 metadata probes
without downloading bulk GRIB2 payloads.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
from dataclasses import dataclass
import datetime as dt
from email.utils import parsedate_to_datetime
import json
import os
from pathlib import Path
import re
import ssl
import subprocess
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

S3_NS = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}
DWD_ROW_RE = re.compile(
    r'<a href="([^"]+)">[^<]+</a>\s+(\d{2}-[A-Za-z]{3}-\d{4}\s+\d{2}:\d{2}:\d{2})'
)
NOMADS_ROW_RE = re.compile(
    r'<a href="([^"]+)">[^<]+</a>\s+(\d{2}-[A-Za-z]{3}-\d{4}\s+\d{2}:\d{2})',
    re.IGNORECASE,
)

CSV_FIELDS = [
    "model_id",
    "family",
    "model_type",
    "mode",
    "display_name",
    "run_init_utc",
    "upstream_source",
    "upstream_f072_utc",
    "upstream_f072_min",
    "upstream_full_horizon_hr",
    "upstream_full_utc",
    "upstream_full_min",
    "openmeteo_domain",
    "openmeteo_avail_utc",
    "openmeteo_api_min",
    "openmeteo_overhead_min",
    "first_observed_utc",
    "last_updated_utc",
]


@dataclass(frozen=True)
class ModelSpec:
    model_id: str
    family: str
    model_type: str  # Physics | AI
    mode: str        # Deterministic | Ensemble
    display_name: str
    upstream_kind: str  # ecmwf_s3 | noaa_s3 | dwd_http
    upstream_source: str
    upstream_subpath: str
    openmeteo_domain: str
    cycles: tuple[str, ...] = ("00", "06", "12", "18")


MODELS: tuple[ModelSpec, ...] = (
    ModelSpec(
        model_id="ecmwf_ifs_det",
        family="ECMWF",
        model_type="Physics",
        mode="Deterministic",
        display_name="ECMWF IFS (Det)",
        upstream_kind="ecmwf_s3",
        upstream_source="ecmwf-forecasts S3",
        upstream_subpath="ifs/0p25/oper",
        openmeteo_domain="ecmwf_ifs025",
    ),
    ModelSpec(
        model_id="ecmwf_ifs_ens",
        family="ECMWF",
        model_type="Physics",
        mode="Ensemble",
        display_name="ECMWF IFS-ENS (Ens)",
        upstream_kind="ecmwf_s3",
        upstream_source="ecmwf-forecasts S3",
        upstream_subpath="ifs/0p25/enfo",
        openmeteo_domain="ecmwf_ifs025_ensemble",
    ),
    ModelSpec(
        model_id="ecmwf_aifs_det",
        family="ECMWF",
        model_type="AI",
        mode="Deterministic",
        display_name="ECMWF AIFS (AI Det)",
        upstream_kind="ecmwf_s3",
        upstream_source="ecmwf-forecasts S3",
        upstream_subpath="aifs-single/0p25/oper",
        openmeteo_domain="ecmwf_aifs025_single",
    ),
    ModelSpec(
        model_id="ecmwf_aifs_ens",
        family="ECMWF",
        model_type="AI",
        mode="Ensemble",
        display_name="ECMWF AIFS-ENS (AI Ens)",
        upstream_kind="ecmwf_s3",
        upstream_source="ecmwf-forecasts S3",
        upstream_subpath="aifs-ens/0p25/enfo",
        openmeteo_domain="ecmwf_aifs025_ensemble",
    ),
    ModelSpec(
        model_id="dwd_icon_det",
        family="DWD ICON",
        model_type="Physics",
        mode="Deterministic",
        display_name="DWD ICON (Det)",
        upstream_kind="dwd_http",
        upstream_source="opendata.dwd.de",
        upstream_subpath="icon/p/TOT_PREC/r",
        openmeteo_domain="dwd_icon",
    ),
    ModelSpec(
        model_id="dwd_icon_ens",
        family="DWD ICON",
        model_type="Physics",
        mode="Ensemble",
        display_name="DWD ICON-EPS (Ens)",
        upstream_kind="dwd_http",
        upstream_source="opendata.dwd.de",
        upstream_subpath="icon-eps/p/TOT_PREC/r",
        openmeteo_domain="dwd_icon_eps",
    ),
    ModelSpec(
        model_id="dwd_aicon_det",
        family="DWD ICON",
        model_type="AI",
        mode="Deterministic",
        display_name="DWD AICON (AI Det)",
        upstream_kind="dwd_http",
        upstream_source="opendata.dwd.de",
        upstream_subpath="aicon/p/TOT_PREC/r",
        openmeteo_domain="dwd_aicon_global_native",
    ),
    ModelSpec(
        model_id="noaa_gfs_det",
        family="NOAA GFS",
        model_type="Physics",
        mode="Deterministic",
        display_name="NOAA GFS (Det)",
        upstream_kind="noaa_nomads",
        upstream_source="nomads.ncep.noaa.gov",
        upstream_subpath="gfs",
        openmeteo_domain="ncep_gfs025",
    ),
    ModelSpec(
        model_id="noaa_gefs_ens",
        family="NOAA GFS",
        model_type="Physics",
        mode="Ensemble",
        display_name="NOAA GEFS (Ens)",
        upstream_kind="noaa_s3",
        upstream_source="noaa-gefs-pds S3",
        upstream_subpath="gefs",
        openmeteo_domain="ncep_gefs025",
    ),
    ModelSpec(
        model_id="noaa_aigfs_det",
        family="NOAA GFS",
        model_type="AI",
        mode="Deterministic",
        display_name="NOAA AIGFS (AI Det)",
        upstream_kind="noaa_nomads",
        upstream_source="nomads.ncep.noaa.gov",
        upstream_subpath="aigfs",
        openmeteo_domain="ncep_aigfs025",
    ),
    ModelSpec(
        model_id="noaa_aigefs_ens",
        family="NOAA GFS",
        model_type="AI",
        mode="Ensemble",
        display_name="NOAA AIGEFS (AI Ens)",
        upstream_kind="noaa_nomads",
        upstream_source="nomads.ncep.noaa.gov",
        upstream_subpath="aigefs",
        openmeteo_domain="ncep_aigefs025",
    ),
)


def iso_utc(ts: dt.datetime) -> str:
    return ts.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso_utc(value: str | None) -> dt.datetime | None:
    if not value:
        return None
    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


def minutes_between(later: dt.datetime | None, earlier: dt.datetime | None) -> float | None:
    if later is None or earlier is None:
        return None
    return round((later - earlier).total_seconds() / 60.0, 2)


def http_get_bytes(url: str, timeout: int = 12) -> tuple[int, bytes]:
    """Fetch URL with TLS verification, falling back to OS curl on Windows CA gaps."""
    req = urllib.request.Request(url, headers={"User-Agent": "nwp-latency-monitor/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, b""
    except (urllib.error.URLError, ssl.SSLError, ConnectionResetError, TimeoutError) as err:
        # Windows Python bundles its own OpenSSL CAs that may lack DWD's German Telekom root;
        # curl.exe uses Windows Schannel with full OS trust validation (no -k / insecure flags).
        if os.name == "nt":
            try:
                proc = subprocess.run(
                    ["curl.exe", "-sSL", "--max-time", str(timeout), "-w", "\n%{http_code}", url],
                    capture_output=True,
                    check=False,
                )
                if proc.returncode == 0 and b"\n" in proc.stdout:
                    body, code_bytes = proc.stdout.rsplit(b"\n", 1)
                    return int(code_bytes.decode("ascii").strip()), body
            except Exception:
                pass
        raise RuntimeError(f"GET failed for {url}: {err}") from err


def http_head_last_modified(url: str, timeout: int = 12) -> dt.datetime | None:
    """Issue HTTP HEAD and parse Last-Modified header in UTC."""
    req = urllib.request.Request(
        url,
        method="HEAD",
        headers={"User-Agent": "nwp-latency-monitor/1.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            lm = resp.headers.get("Last-Modified")
            return parsedate_to_datetime(lm).astimezone(dt.timezone.utc) if lm else None
    except urllib.error.HTTPError as err:
        if err.code in (403, 404):
            return None
        raise
    except (urllib.error.URLError, ssl.SSLError, ConnectionResetError, TimeoutError):
        if os.name == "nt":
            proc = subprocess.run(
                ["curl.exe", "-sSIL", "--max-time", str(timeout), url],
                capture_output=True,
                check=False,
            )
            if proc.returncode == 0:
                for line in proc.stdout.decode("utf-8", errors="ignore").splitlines():
                    if line.lower().startswith("last-modified:"):
                        val = line.split(":", 1)[1].strip()
                        return parsedate_to_datetime(val).astimezone(dt.timezone.utc)
        return None


def s3_list_timestamps(bucket_host: str, prefix: str) -> list[tuple[str, dt.datetime]]:
    url = f"https://{bucket_host}/?list-type=2&prefix={prefix}&max-keys=10"
    status, body = http_get_bytes(url)
    if status != 200 or not body:
        return []
    root = ET.fromstring(body)
    items: list[tuple[str, dt.datetime]] = []
    for node in root.findall(".//s3:Contents", S3_NS):
        key_node = node.find("s3:Key", S3_NS)
        lm_node = node.find("s3:LastModified", S3_NS)
        if key_node is not None and lm_node is not None and key_node.text and lm_node.text:
            lm = parse_iso_utc(lm_node.text)
            if lm is not None:
                items.append((key_node.text, lm))
    return items


def check_ecmwf_s3(spec: ModelSpec, init_dt: dt.datetime) -> dict[str, object] | None:
    ymd = init_dt.strftime("%Y%m%d")
    cc = init_dt.strftime("%H")
    base = f"{ymd}/{cc}z/{spec.upstream_subpath}/{ymd}{cc}0000"
    full_step = 240 if cc in ("00", "12") else 144

    f72_items = s3_list_timestamps("ecmwf-forecasts.s3.eu-central-1.amazonaws.com", f"{base}-72h-")
    full_items = s3_list_timestamps("ecmwf-forecasts.s3.eu-central-1.amazonaws.com", f"{base}-{full_step}h-")
    if not f72_items and not full_items:
        return None
    f72_ts = max((ts for _, ts in f72_items), default=None)
    full_ts = max((ts for _, ts in full_items), default=None)
    return {
        "upstream_f072_utc": iso_utc(f72_ts) if f72_ts else "",
        "upstream_f072_min": minutes_between(f72_ts, init_dt),
        "upstream_full_horizon_hr": full_step if full_ts else "",
        "upstream_full_utc": iso_utc(full_ts) if full_ts else "",
        "upstream_full_min": minutes_between(full_ts, init_dt),
    }


def check_noaa_nomads(spec: ModelSpec, init_dt: dt.datetime) -> dict[str, object] | None:
    ymd = init_dt.strftime("%Y%m%d")
    cc = init_dt.strftime("%H")
    full_step = 240

    if spec.upstream_subpath == "gfs":
        base = f"https://nomads.ncep.noaa.gov/pub/data/nccf/com/gfs/prod/gfs.{ymd}/{cc}/atmos"
        f72_ts = http_head_last_modified(f"{base}/gfs.t{cc}z.pgrb2.0p25.f072")
        full_ts = http_head_last_modified(f"{base}/gfs.t{cc}z.pgrb2.0p25.f{full_step:03d}")
    elif spec.upstream_subpath in ("aigfs", "aigefs"):
        if spec.upstream_subpath == "aigfs":
            dir_url = f"https://nomads.ncep.noaa.gov/pub/data/nccf/com/aigfs/prod/aigfs.{ymd}/{cc}/model/atmos/grib2/"
            f72_name = f"aigfs.t{cc}z.pres.f072.grib2"
            full_name = f"aigfs.t{cc}z.pres.f{full_step:03d}.grib2"
        else:
            dir_url = f"https://nomads.ncep.noaa.gov/pub/data/nccf/com/aigefs/prod/aigefs.{ymd}/{cc}/mem000/model/atmos/grib2/"
            f72_name = f"aigefs.t{cc}z.pres.f072.grib2"
            full_name = f"aigefs.t{cc}z.pres.f{full_step:03d}.grib2"

        status, body = http_get_bytes(dir_url)
        if status != 200 or not body:
            return None
        html = body.decode("utf-8", errors="ignore")
        timestamps: dict[str, dt.datetime] = {}
        for href, stamp_str in NOMADS_ROW_RE.findall(html):
            if href in (f72_name, full_name):
                ts = dt.datetime.strptime(stamp_str, "%d-%b-%Y %H:%M").replace(tzinfo=dt.timezone.utc)
                timestamps[href] = ts
        f72_ts = timestamps.get(f72_name)
        full_ts = timestamps.get(full_name)
    else:
        raise ValueError(f"Unsupported NOMADS subpath: {spec.upstream_subpath}")

    if f72_ts is None and full_ts is None:
        return None
    return {
        "upstream_f072_utc": iso_utc(f72_ts) if f72_ts else "",
        "upstream_f072_min": minutes_between(f72_ts, init_dt),
        "upstream_full_horizon_hr": full_step if full_ts else "",
        "upstream_full_utc": iso_utc(full_ts) if full_ts else "",
        "upstream_full_min": minutes_between(full_ts, init_dt),
    }


def check_noaa_s3(spec: ModelSpec, init_dt: dt.datetime) -> dict[str, object] | None:
    ymd = init_dt.strftime("%Y%m%d")
    cc = init_dt.strftime("%H")
    full_step = 240

    if spec.upstream_subpath == "gfs":
        host = "noaa-gfs-bdp-pds.s3.amazonaws.com"
        p72 = f"gfs.{ymd}/{cc}/atmos/gfs.t{cc}z.pgrb2.0p25.f072"
        pfull = f"gfs.{ymd}/{cc}/atmos/gfs.t{cc}z.pgrb2.0p25.f{full_step:03d}"
    elif spec.upstream_subpath == "gefs":
        host = "noaa-gefs-pds.s3.amazonaws.com"
        p72 = f"gefs.{ymd}/{cc}/atmos/pgrb2sp25/geavg.t{cc}z.pgrb2s.0p25.f072"
        pfull = f"gefs.{ymd}/{cc}/atmos/pgrb2sp25/geavg.t{cc}z.pgrb2s.0p25.f{full_step:03d}"
    elif spec.upstream_subpath == "aigfs":
        host = "noaa-nws-graphcastgfs-pds.s3.amazonaws.com"
        p72 = f"aigfs.{ymd}/{cc}/model/atmos/grib2/aigfs.t{cc}z.pres.f072.grib2"
        pfull = f"aigfs.{ymd}/{cc}/model/atmos/grib2/aigfs.t{cc}z.pres.f{full_step:03d}.grib2"
    elif spec.upstream_subpath == "aigefs":
        host = "noaa-nws-graphcastgfs-pds.s3.amazonaws.com"
        p72 = f"EAGLE_ensemble/aigefs.{ymd}/{cc}/mem000/model/atmos/grib2/aigefs.t{cc}z.pres.f072.grib2"
        pfull = f"EAGLE_ensemble/aigefs.{ymd}/{cc}/mem000/model/atmos/grib2/aigefs.t{cc}z.pres.f{full_step:03d}.grib2"
    else:
        raise ValueError(f"Unsupported NOAA subpath: {spec.upstream_subpath}")

    f72_items = s3_list_timestamps(host, p72)
    full_items = s3_list_timestamps(host, pfull)
    if not f72_items and not full_items:
        return None
    f72_ts = max((ts for _, ts in f72_items), default=None)
    full_ts = max((ts for _, ts in full_items), default=None)
    return {
        "upstream_f072_utc": iso_utc(f72_ts) if f72_ts else "",
        "upstream_f072_min": minutes_between(f72_ts, init_dt),
        "upstream_full_horizon_hr": full_step if full_ts else "",
        "upstream_full_utc": iso_utc(full_ts) if full_ts else "",
        "upstream_full_min": minutes_between(full_ts, init_dt),
    }


def check_noaa_nomads(spec: ModelSpec, init_dt: dt.datetime) -> dict[str, object] | None:
    ymd = init_dt.strftime("%Y%m%d")
    cc = init_dt.strftime("%H")
    full_step = 240

    if spec.upstream_subpath == "gfs":
        base = f"https://nomads.ncep.noaa.gov/pub/data/nccf/com/gfs/prod/gfs.{ymd}/{cc}/atmos"
        f72_ts = http_head_last_modified(f"{base}/gfs.t{cc}z.pgrb2.0p25.f072")
        full_ts = http_head_last_modified(f"{base}/gfs.t{cc}z.pgrb2.0p25.f{full_step:03d}")
    elif spec.upstream_subpath in ("aigfs", "aigefs"):
        if spec.upstream_subpath == "aigfs":
            dir_url = f"https://nomads.ncep.noaa.gov/pub/data/nccf/com/aigfs/prod/aigfs.{ymd}/{cc}/model/atmos/grib2/"
            f72_name = f"aigfs.t{cc}z.pres.f072.grib2"
            full_name = f"aigfs.t{cc}z.pres.f{full_step:03d}.grib2"
        else:
            dir_url = f"https://nomads.ncep.noaa.gov/pub/data/nccf/com/aigefs/prod/aigefs.{ymd}/{cc}/mem000/model/atmos/grib2/"
            f72_name = f"aigefs.t{cc}z.pres.f072.grib2"
            full_name = f"aigefs.t{cc}z.pres.f{full_step:03d}.grib2"

        status, body = http_get_bytes(dir_url)
        if status != 200 or not body:
            return None
        html = body.decode("utf-8", errors="ignore")
        timestamps: dict[str, dt.datetime] = {}
        for href, stamp_str in NOMADS_ROW_RE.findall(html):
            if href in (f72_name, full_name):
                ts = dt.datetime.strptime(stamp_str, "%d-%b-%Y %H:%M").replace(tzinfo=dt.timezone.utc)
                timestamps[href] = ts
        f72_ts = timestamps.get(f72_name)
        full_ts = timestamps.get(full_name)
    else:
        raise ValueError(f"Unsupported NOMADS subpath: {spec.upstream_subpath}")

    if f72_ts is None and full_ts is None:
        return None
    return {
        "upstream_f072_utc": iso_utc(f72_ts) if f72_ts else "",
        "upstream_f072_min": minutes_between(f72_ts, init_dt),
        "upstream_full_horizon_hr": full_step if full_ts else "",
        "upstream_full_utc": iso_utc(full_ts) if full_ts else "",
        "upstream_full_min": minutes_between(full_ts, init_dt),
    }


def check_dwd_http(spec: ModelSpec, init_dt: dt.datetime) -> dict[str, object] | None:
    run_encoded = init_dt.strftime("%Y-%m-%dT%H%%3A00")
    step_dir = "e/01/s/" if spec.model_id == "dwd_icon_ens" else "s/"
    url = f"https://opendata.dwd.de/weather/nwp/v1/m/{spec.upstream_subpath}/{run_encoded}/{step_dir}"
    status, body = http_get_bytes(url)
    if status != 200 or not body:
        return None

    html = body.decode("utf-8", errors="ignore")
    steps: dict[int, dt.datetime] = {}
    for href, stamp_str in DWD_ROW_RE.findall(html):
        m = re.match(r"PT(\d{3})H00M\.grib2$", href)
        if not m:
            continue
        hr = int(m.group(1))
        ts = dt.datetime.strptime(stamp_str, "%d-%b-%Y %H:%M:%S").replace(tzinfo=dt.timezone.utc)
        steps[hr] = ts

    if not steps:
        return None
    f72_ts = steps.get(72)
    max_hr = max(steps)
    # Only record full horizon once at least 120h exists to avoid logging mid-upload partial runs as complete
    full_ts = max(steps.values()) if max_hr >= 120 else None
    return {
        "upstream_f072_utc": iso_utc(f72_ts) if f72_ts else "",
        "upstream_f072_min": minutes_between(f72_ts, init_dt),
        "upstream_full_horizon_hr": max_hr if full_ts else "",
        "upstream_full_utc": iso_utc(full_ts) if full_ts else "",
        "upstream_full_min": minutes_between(full_ts, init_dt),
    }


def fetch_openmeteo_meta(spec: ModelSpec) -> tuple[dt.datetime, dt.datetime] | None:
    url = f"https://api.open-meteo.com/data/{spec.openmeteo_domain}/static/meta.json"
    status, body = http_get_bytes(url)
    if status != 200 or not body:
        return None
    payload = json.loads(body.decode("utf-8"))
    init_unix = payload.get("last_run_initialisation_time")
    avail_unix = payload.get("last_run_availability_time")
    if not init_unix or not avail_unix:
        return None
    init_dt = dt.datetime.fromtimestamp(int(init_unix), tz=dt.timezone.utc)
    avail_dt = dt.datetime.fromtimestamp(int(avail_unix), tz=dt.timezone.utc)
    return init_dt, avail_dt


def enumerate_cycles(now_utc: dt.datetime, lookback_hours: int) -> list[dt.datetime]:
    start = now_utc - dt.timedelta(hours=lookback_hours)
    cursor = start.replace(minute=0, second=0, microsecond=0)
    cycles: list[dt.datetime] = []
    while cursor <= now_utc:
        if cursor.hour in (0, 6, 12, 18):
            cycles.append(cursor)
        cursor += dt.timedelta(hours=1)
    return cycles


def load_existing_rows(csv_path: Path) -> dict[tuple[str, str], dict[str, str]]:
    rows: dict[tuple[str, str], dict[str, str]] = {}
    if not csv_path.exists():
        return rows
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            rows[(row["model_id"], row["run_init_utc"])] = row
    return rows


def probe_one_upstream(spec: ModelSpec, init_dt: dt.datetime) -> tuple[str, dt.datetime, dict[str, object] | None]:
    try:
        if spec.upstream_kind == "ecmwf_s3":
            res = check_ecmwf_s3(spec, init_dt)
        elif spec.upstream_kind == "noaa_s3":
            res = check_noaa_s3(spec, init_dt)
        elif spec.upstream_kind == "noaa_nomads":
            res = check_noaa_nomads(spec, init_dt)
        elif spec.upstream_kind == "dwd_http":
            res = check_dwd_http(spec, init_dt)
        else:
            res = None
        return spec.model_id, init_dt, res
    except Exception as exc:
        print(f"WARN upstream {spec.model_id} {iso_utc(init_dt)}: {exc}")
        return spec.model_id, init_dt, None


def probe_one_openmeteo(spec: ModelSpec) -> tuple[str, tuple[dt.datetime, dt.datetime] | None]:
    try:
        return spec.model_id, fetch_openmeteo_meta(spec)
    except Exception as exc:
        print(f"WARN openmeteo {spec.model_id}: {exc}")
        return spec.model_id, None


def upsert_row(
    rows: dict[tuple[str, str], dict[str, str]],
    spec: ModelSpec,
    run_init_str: str,
    now_str: str,
) -> dict[str, str]:
    key = (spec.model_id, run_init_str)
    if key not in rows:
        rows[key] = {field: "" for field in CSV_FIELDS}
        rows[key].update(
            {
                "model_id": spec.model_id,
                "family": spec.family,
                "model_type": spec.model_type,
                "mode": spec.mode,
                "display_name": spec.display_name,
                "run_init_utc": run_init_str,
                "upstream_source": spec.upstream_source,
                "openmeteo_domain": spec.openmeteo_domain,
                "first_observed_utc": now_str,
                "last_updated_utc": now_str,
            }
        )
    return rows[key]


def run_check(data_dir: Path, lookback_hours: int) -> int:
    now_utc = dt.datetime.now(dt.timezone.utc)
    now_str = iso_utc(now_utc)
    data_dir.mkdir(parents=True, exist_ok=True)
    csv_path = data_dir / "latency_log.csv"
    state_path = data_dir / "state.json"

    rows = load_existing_rows(csv_path)
    cycles = enumerate_cycles(now_utc, lookback_hours)
    spec_by_id = {s.model_id: s for s in MODELS}

    upstream_tasks = [(s, c) for s in MODELS for c in cycles]
    changed = 0

    with ThreadPoolExecutor(max_workers=14) as pool:
        up_futures = [pool.submit(probe_one_upstream, s, c) for s, c in upstream_tasks]
        om_futures = [pool.submit(probe_one_openmeteo, s) for s in MODELS]

        for fut in as_completed(up_futures):
            model_id, init_dt, res = fut.result()
            if not res:
                continue
            spec = spec_by_id[model_id]
            run_str = iso_utc(init_dt)
            row = upsert_row(rows, spec, run_str, now_str)
            before = dict(row)
            for k, v in res.items():
                if v not in ("", None):
                    row[k] = str(v)
            if row != before:
                row["last_updated_utc"] = now_str
                changed += 1

        for fut in as_completed(om_futures):
            model_id, om_res = fut.result()
            if not om_res:
                continue
            init_dt, avail_dt = om_res
            spec = spec_by_id[model_id]
            run_str = iso_utc(init_dt)
            row = upsert_row(rows, spec, run_str, now_str)
            before = dict(row)
            api_min = minutes_between(avail_dt, init_dt)
            row["openmeteo_avail_utc"] = iso_utc(avail_dt)
            if api_min is not None:
                row["openmeteo_api_min"] = str(api_min)
            if row != before:
                row["last_updated_utc"] = now_str
                changed += 1

    # Recompute Open-Meteo ingestion overhead whenever both sides are present
    for row in rows.values():
        up_full = row.get("upstream_full_min")
        om_min = row.get("openmeteo_api_min")
        if up_full and om_min:
            overhead = round(float(om_min) - float(up_full), 2)
            row["openmeteo_overhead_min"] = str(overhead)

    ordered = sorted(rows.values(), key=lambda r: (r["run_init_utc"], r["model_id"]))
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        writer.writeheader()
        writer.writerows(ordered)

    latest_state = {}
    for row in ordered:
        latest_state[row["model_id"]] = {
            "latest_run_utc": row["run_init_utc"],
            "upstream_full_min": row["upstream_full_min"],
            "openmeteo_api_min": row["openmeteo_api_min"],
            "openmeteo_overhead_min": row["openmeteo_overhead_min"],
        }
    state_payload = {
        "last_checked_utc": now_str,
        "total_records": len(ordered),
        "latest_by_model": latest_state,
    }
    state_path.write_text(json.dumps(state_payload, indent=2), encoding="utf-8")
    print(f"OK|checked_utc={now_str}|records={len(ordered)}|updated={changed}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Check NWP latency across Upstream and Open-Meteo.")
    parser.add_argument("--data-dir", default="data", help="Directory holding latency_log.csv and state.json")
    parser.add_argument("--lookback-hours", type=int, default=30, help="Hours back to probe synoptic runs")
    args = parser.parse_args()
    return run_check(Path(args.data_dir), args.lookback_hours)


if __name__ == "__main__":
    raise SystemExit(main())
