"""AdMob Network and Mediation reports, aggregated from the simulated impressions.

Each report day is published three times (D+1, D+2, D+3) with small earnings revisions, as
the AdMob API does while a day is still estimated. Only snapshots already published by the
simulation's as-of date (the day after the last simulated day) are written.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import duckdb
import numpy as np
import pyarrow as pa

from adinsight.sim.world import World

RESTRICTIONS = np.array(["NONE", "LIMITED_ADS"], dtype=object)
PLATFORMS = np.array(["Android", "iOS"], dtype=object)


def _rows(w: World) -> pa.Table:
    """One row per ad row (user-day x format x restriction) with its dimensions and totals."""
    cfg, idx = w.cfg, w.index
    ud = w.ar_ud
    users = w.ud_user[ud]
    app_idx = w.u_app[users]
    sdk_of = {}
    for app in cfg.apps:
        for r in w.releases[app.app_id]:
            sdk_of[(app.app_id, r.version)] = r.sdk
    version = w.versions[w.ud_version[ud]]
    app_ids = np.array(idx.apps, dtype=object)[app_idx]
    sdk = np.array([sdk_of[(a, v)] for a, v in zip(app_ids, version, strict=True)], dtype=object)
    tier = np.array([cfg.countries[c].tier for c in idx.countries], dtype=object)
    return pa.table(
        {
            "day": w.ud_day[ud].astype(np.int32),
            "app_id": app_ids,
            "format": np.array(idx.formats, dtype=object)[w.ar_fmt],
            "country": np.array(idx.countries, dtype=object)[w.u_country[users]],
            "tier": tier[w.u_country[users]],
            "platform": PLATFORMS[w.u_platform[users]],
            "app_version": version,
            "sdk": sdk,
            "restriction": RESTRICTIONS[w.ar_restricted],
            "requests": w.ar_requests,
            "matched": w.ar_matched,
            "impressions": w.src_imps.sum(axis=1),
            "clicks": w.src_clicks.sum(axis=1),
            "earnings_micros": w.src_earn_micros.sum(axis=1),
        }
    )


def _source_rows(w: World, rows: pa.Table) -> pa.Table:
    """Long table: ad row x ad source that takes part in that format's mediation group."""
    cfg, idx = w.cfg, w.index
    n_src = len(idx.sources)
    fmt = w.ar_fmt
    eligible = np.array(
        [[cfg.ad_sources[s].share.get(f, 0.0) > 0 for s in idx.sources] for f in idx.formats]
    )[fmt]
    r, s = np.nonzero(eligible)
    del n_src
    return pa.table(
        {
            "day": rows["day"].to_numpy()[r],
            "app_id": rows["app_id"].to_numpy(zero_copy_only=False)[r],
            "format": rows["format"].to_numpy(zero_copy_only=False)[r],
            "country": rows["country"].to_numpy(zero_copy_only=False)[r],
            "tier": rows["tier"].to_numpy(zero_copy_only=False)[r],
            "ad_source": np.array(idx.sources, dtype=object)[s],
            "requests": w.ar_requests[r],
            "matched": w.src_matched[r, s],
            "impressions": w.src_imps[r, s],
            "clicks": w.src_clicks[r, s],
            "earnings_micros": w.src_earn_micros[r, s],
        }
    )


def _snapshots(w: World, final: pa.Table, rng: np.random.Generator, source: str) -> pa.Table:
    """Final earnings get a small AdMob-vs-Firebase deviation; earlier snapshots are revised."""
    cfg = w.cfg
    n = final.num_rows
    earn = final["earnings_micros"].to_numpy().astype(np.float64)
    earn = earn * (1 + rng.normal(0, cfg.admob_vs_firebase_sd, n))
    days = final["day"].to_numpy()
    apps = final["app_id"].to_numpy(zero_copy_only=False)
    day0 = datetime.combine(cfg.start_date, datetime.min.time(), tzinfo=UTC)
    as_of = cfg.days  # day index of the as-of date (day after the last simulated day)
    delays = np.array(
        [w.effects.delay_days(source, a, int(d)) for a, d in zip(apps, days, strict=True)]
    )
    parts = []
    for k, snap in enumerate(cfg.snapshots, start=1):
        factor = 1 + snap.bias + rng.normal(0, snap.sd, n) if snap.sd else np.full(n, 1 + snap.bias)
        lag = np.maximum(snap.lag_days, delays)
        keep = (days + lag <= as_of) & (snap.lag_days >= delays)
        if not keep.any():
            continue
        loaded = [
            day0 + timedelta(days=int(d + g), hours=6)
            for d, g in zip(days[keep], lag[keep], strict=True)
        ]
        t = final.filter(pa.array(keep))
        t = t.set_column(
            t.schema.get_field_index("earnings_micros"),
            "earnings_micros",
            pa.array(np.rint(earn[keep] * factor[keep]).astype(np.int64)),
        )
        t = t.append_column("_snapshot", pa.array(np.full(keep.sum(), k, dtype=np.int8)))
        t = t.append_column("_loaded_at", pa.array(loaded, type=pa.timestamp("us", tz="UTC")))
        parts.append(t)
    return pa.concat_tables(parts)


def network_report(w: World, rng: np.random.Generator) -> pa.Table:
    cfg = w.cfg
    rows = _rows(w)
    con = duckdb.connect()
    con.register("r", rows)
    final = con.sql(
        """
        SELECT day, app_id, format, country, platform, app_version, sdk, restriction,
               sum(requests)::BIGINT AS requests, sum(matched)::BIGINT AS matched,
               sum(impressions)::BIGINT AS impressions, sum(clicks)::BIGINT AS clicks,
               sum(earnings_micros)::BIGINT AS earnings_micros
        FROM r
        GROUP BY ALL
        ORDER BY day, app_id, format, country, platform, app_version, sdk, restriction
        """
    ).to_arrow_table()
    snaps = _snapshots(w, final, rng, "admob_network")
    return _to_api_columns(w, snaps, cfg, network=True)


def mediation_report(w: World, rng: np.random.Generator) -> pa.Table:
    cfg = w.cfg
    rows = _rows(w)
    long = _source_rows(w, rows)
    con = duckdb.connect()
    con.register("r", long)
    final = con.sql(
        """
        SELECT day, app_id, format, country, tier, ad_source,
               sum(requests)::BIGINT AS requests, sum(matched)::BIGINT AS matched,
               sum(impressions)::BIGINT AS impressions, sum(clicks)::BIGINT AS clicks,
               sum(earnings_micros)::BIGINT AS earnings_micros
        FROM r
        GROUP BY ALL
        ORDER BY day, app_id, format, country, ad_source
        """
    ).to_arrow_table()
    snaps = _snapshots(w, final, rng, "admob_mediation")
    return _to_api_columns(w, snaps, cfg, network=False)


def _to_api_columns(w: World, t: pa.Table, cfg, *, network: bool) -> pa.Table:
    """Rename to AdMob API field names (DATE as YYYYMMDD, earnings in micros)."""
    apps = {a.app_id: a for a in cfg.apps}
    app_col = t["app_id"].to_numpy(zero_copy_only=False)
    fmt_col = t["format"].to_numpy(zero_copy_only=False)
    day0 = cfg.start_date
    dates = np.array(
        [(day0 + timedelta(days=int(d))).strftime("%Y%m%d") for d in t["day"].to_numpy()],
        dtype=object,
    )
    ad_unit = np.array(
        [
            f"{apps[a].admob_app_id.split('~')[0]}/{_unit_number(cfg, a, f)}"
            for a, f in zip(app_col, fmt_col, strict=True)
        ],
        dtype=object,
    )
    ad_unit_name = np.array(
        [
            f"{apps[a].short}_{cfg.formats[f].short}_main"
            for a, f in zip(app_col, fmt_col, strict=True)
        ],
        dtype=object,
    )
    cols = {
        "DATE": dates,
        "APP": np.array([apps[a].admob_app_id for a in app_col], dtype=object),
        "AD_UNIT": ad_unit,
        "AD_UNIT_NAME": ad_unit_name,
        "FORMAT": np.array([cfg.formats[f].code for f in fmt_col], dtype=object),
        "COUNTRY": t["country"],
    }
    if network:
        cols |= {
            "PLATFORM": t["platform"],
            "APP_VERSION_NAME": t["app_version"],
            "GMA_SDK_VERSION": t["sdk"],
            "SERVING_RESTRICTION": t["restriction"],
        }
    else:
        tier = t["tier"].to_numpy(zero_copy_only=False)
        cols |= {
            "AD_SOURCE": np.array(
                [cfg.ad_sources[s].name for s in t["ad_source"].to_numpy(zero_copy_only=False)],
                dtype=object,
            ),
            "AD_SOURCE_ID": t["ad_source"],
            "MEDIATION_GROUP": np.array(
                [
                    f"{apps[a].short}_{cfg.formats[f].short}_{tr}"
                    for a, f, tr in zip(app_col, fmt_col, tier, strict=True)
                ],
                dtype=object,
            ),
        }
    earnings = t["earnings_micros"].to_numpy()
    impressions = t["impressions"].to_numpy()
    cols |= {
        "AD_REQUESTS": t["requests"],
        "MATCHED_REQUESTS": t["matched"],
        "IMPRESSIONS": t["impressions"],
        "CLICKS": t["clicks"],
        "ESTIMATED_EARNINGS": t["earnings_micros"],  # micros, as the API returns
    }
    if not network:
        observed = np.where(impressions > 0, earnings / np.maximum(impressions, 1) / 1_000, np.nan)
        cols["OBSERVED_ECPM"] = pa.array(np.round(observed, 4), mask=impressions == 0)
    cols |= {"_snapshot": t["_snapshot"], "_loaded_at": t["_loaded_at"]}
    return pa.table(cols)


def _unit_number(cfg, app_id: str, fmt: str) -> int:
    a = [x.app_id for x in cfg.apps].index(app_id)
    f = list(cfg.formats).index(fmt)
    return 2_000_000_000 + a * 100 + f
