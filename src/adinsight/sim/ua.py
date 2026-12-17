"""User acquisition sources: an MMP install log (one row per install) and Google Ads spend.

The MMP log covers every install, organic included, so installs reconcile with Firebase
`first_open`. Paid channels other than Google Ads report their cost per install in the MMP
log; Google Ads cost comes from its own daily report in `cost_micros`.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import numpy as np
import pyarrow as pa

from adinsight.sim.world import World

PLATFORMS = np.array(["android", "ios"], dtype=object)


def mmp_installs(w: World, rng: np.random.Generator) -> pa.Table:
    cfg = w.cfg
    day0 = datetime.combine(cfg.start_date, datetime.min.time(), tzinfo=UTC)
    in_window = np.nonzero(w.u_install_day >= 0)[0]
    order = in_window[np.lexsort((w.u_install_sec[in_window], w.u_install_day[in_window]))]
    camp = [w.campaigns[c] for c in w.u_campaign[order]]
    channels = np.array([c.channel for c in camp], dtype=object)
    is_google = channels == "google_ads"
    is_organic = channels == "organic"
    cost = np.where(is_google | is_organic, np.nan, w.u_cpi[order])
    days = w.u_install_day[order]
    apps = [cfg.apps[a] for a in w.u_app[order]]
    install_time = [
        day0 + timedelta(days=int(d), seconds=int(s))
        for d, s in zip(days, w.u_install_sec[order], strict=True)
    ]
    delays = np.array(
        [w.effects.delay_days("mmp", a.app_id, int(d)) for a, d in zip(apps, days, strict=True)]
    )
    loaded = [
        day0 + timedelta(days=int(d) + 1 + int(x), hours=5)
        for d, x in zip(days, delays, strict=True)
    ]
    af_ids = rng.integers(10**12, 10**13, size=len(order))
    return pa.table(
        {
            "appsflyer_id": pa.array([f"{x}-{y:07d}" for x, y in zip(af_ids, order, strict=True)]),
            "app_id": pa.array([a.bundle_id for a in apps]),
            "platform": pa.array(PLATFORMS[w.u_platform[order]]),
            "install_time": pa.array(install_time, type=pa.timestamp("us", tz="UTC")),
            "country_code": pa.array(np.array(w.index.countries, dtype=object)[w.u_country[order]]),
            "media_source": pa.array([cfg.channels[c.channel].media_source for c in camp]),
            "campaign": pa.array([c.campaign_id for c in camp]),
            "cost_value": pa.array(np.round(cost, 4), mask=np.isnan(cost)),
            "cost_currency": pa.array(np.where(np.isnan(cost), None, "USD")),
            "customer_user_id": pa.array(w.u_pseudo_id[order]),
            "_loaded_at": pa.array(loaded, type=pa.timestamp("us", tz="UTC")),
        }
    )


def google_ads_spend(w: World, rng: np.random.Generator) -> pa.Table:
    """Daily report per campaign x country (geo target), cost in micros."""
    cfg = w.cfg
    camp_channel = np.array([c.channel for c in w.campaigns], dtype=object)
    keep = (camp_channel[w.cell_campaign] == "google_ads") & (w.cell_day >= 0)
    day = w.cell_day[keep]
    installs = w.cell_installs[keep]
    cost = installs * w.cell_cpi[keep]
    clicks = np.maximum(installs, np.rint(installs / rng.uniform(0.18, 0.3, size=len(day)))).astype(
        np.int64
    )
    impressions = np.rint(clicks / rng.uniform(0.012, 0.025, size=len(day))).astype(np.int64)
    day0 = datetime.combine(cfg.start_date, datetime.min.time(), tzinfo=UTC)
    t = pa.table(
        {
            "segments_date": pa.array(
                [(cfg.start_date + timedelta(days=int(d))).isoformat() for d in day]
            ),
            "customer_id": pa.array(["123-456-7890"] * len(day)),
            "campaign_id": pa.array(
                [_campaign_number(w, c) for c in w.cell_campaign[keep]], type=pa.int64()
            ),
            "campaign_name": pa.array([w.campaigns[c].campaign_id for c in w.cell_campaign[keep]]),
            "geo_target_country": pa.array(
                np.array(w.index.countries, dtype=object)[w.cell_country[keep]]
            ),
            "metrics_cost_micros": pa.array(np.rint(cost * 1e6).astype(np.int64)),
            "metrics_impressions": pa.array(impressions),
            "metrics_clicks": pa.array(clicks),
            "metrics_conversions": pa.array(installs.astype(np.float64)),
            "_loaded_at": pa.array(
                [day0 + timedelta(days=int(d) + 1, hours=3) for d in day],
                type=pa.timestamp("us", tz="UTC"),
            ),
        }
    )
    return t.sort_by(
        [
            ("segments_date", "ascending"),
            ("campaign_name", "ascending"),
            ("geo_target_country", "ascending"),
        ]
    )


def _campaign_number(w: World, c: int) -> int:
    return 21_000_000_000 + c
