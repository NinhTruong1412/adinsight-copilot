"""Operational sources: releases, change log, crash rates, store reviews, experiments, and
the reference tables (apps, ad units, campaigns...) the warehouse dimensions are built from."""

from __future__ import annotations

import csv
import itertools
import math
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import numpy as np
import pyarrow as pa

from adinsight.sim.config import Anomaly
from adinsight.sim.world import World

# Real calendar events in the simulated window (used by dim_calendar and the seasonality
# controls in anomalies.yaml).
CALENDAR_EVENTS = [
    ("2026-05-25", "US", "Memorial Day", "holiday"),
    ("2026-06-19", "US", "Juneteenth", "holiday"),
    ("2026-06-29", None, "End of Q2 budget flush", "budget"),
    ("2026-06-30", None, "End of Q2 budget flush", "budget"),
    ("2026-07-03", "US", "Independence Day (observed)", "holiday"),
    ("2026-07-04", "US", "Independence Day", "holiday"),
    ("2026-07-05", "US", "Independence Day weekend", "holiday"),
]
REVIEW_DATASET = "lava18/google-play-store-apps"
QR_CATEGORIES = {"TOOLS", "PRODUCTIVITY", "PHOTOGRAPHY", "COMMUNICATION", "BUSINESS"}
FALLBACK_REVIEWS = {
    "positive": ["Great app, works perfectly.", "Love it, easy to use.", "Fun and relaxing."],
    "neutral": ["It's okay.", "Decent but could be better."],
    "negative": ["Too many ads.", "Ads every few seconds, uninstalling.", "Keeps crashing."],
    "ads": ["Too many ads, can't play.", "An ad after every level is too much."],
    "broken": ["App crashes after the update.", "Doesn't load anymore since update."],
}
ADS_RE = re.compile(r"\bads?\b|advert", re.IGNORECASE)
BROKEN_RE = re.compile(
    r"crash|freez|not (?:work|load|open)|won'?t (?:load|open)|black screen|bug", re.IGNORECASE
)


def _ts(d: date, hours: float = 9.0) -> datetime:
    return datetime.combine(d, datetime.min.time(), tzinfo=UTC) + timedelta(hours=hours)


def releases_table(w: World) -> pa.Table:
    rows = []
    for app in w.cfg.apps:
        rel = w.releases[app.app_id]
        for i, r in enumerate(rel):
            sdk_bump = i > 0 and rel[i - 1].sdk != r.sdk
            if r.is_hotfix:
                notes = "Hotfix: fixes ads not loading on some devices after the SDK upgrade."
            elif sdk_bump:
                notes = f"New levels and UI polish. Upgrades Google Mobile Ads SDK to {r.sdk}."
            else:
                notes = "Bug fixes and performance improvements."
            rows.append(
                {
                    "app_id": app.app_id,
                    "version": r.version,
                    "release_date": w.cfg.start_date + timedelta(days=r.day),
                    "gma_sdk_version": r.sdk,
                    "is_hotfix": r.is_hotfix,
                    "release_notes": notes,
                }
            )
    return pa.Table.from_pylist(rows)


def _group_name(w: World, a: Anomaly) -> str:
    app = w.cfg.app(a.app)
    tiers = sorted({w.cfg.countries[c].tier for c in a.scope.countries or w.cfg.countries})
    return f"{app.short}_{w.cfg.formats[a.scope.format].short}_{'+'.join(tiers)}"


def change_log(w: World, rng: np.random.Generator) -> pa.Table:
    cfg = w.cfg
    rows: list[dict] = []

    def add(d: date, app_id, kind, entity, old, new, author, text, hours=9.0):
        rows.append(
            {
                "changed_at": _ts(d, hours),
                "app_id": app_id,
                "change_type": kind,
                "entity": entity,
                "old_value": old,
                "new_value": new,
                "author": author,
                "description": text,
            }
        )

    for app in cfg.apps:
        rel = w.releases[app.app_id]
        for prev, r in itertools.pairwise(rel):
            if r.day < 0:
                continue
            d = cfg.start_date + timedelta(days=r.day)
            what = "Hotfix" if r.is_hotfix else "Release"
            sdk = f"; GMA SDK {prev.sdk} -> {r.sdk}" if prev.sdk != r.sdk else ""
            add(
                d,
                app.app_id,
                "release",
                r.version,
                prev.version,
                r.version,
                "release-bot",
                f"{what} {r.version} of {app.name} rolled out to 100% on Google Play "
                f"and App Store{sdk}.",
                8.0,
            )

    for a in w.effects.anomalies:
        if a.app is None:
            continue
        app = cfg.app(a.app)
        after = a.end + timedelta(days=1)
        if a.type == "ad_source_lost_bidding":
            src = cfg.ad_sources[a.scope.ad_source].name
            grp = _group_name(w, a)
            countries = ", ".join(a.scope.countries or [])
            add(
                a.start,
                a.app,
                "mediation",
                grp,
                f"{src} bidding: active",
                f"{src} bidding: no bids",
                "admob-mediation-sync",
                f"{src} returned no bids in mediation group {grp} ({countries}) "
                "after the adapter config sync.",
                7.0,
            )
            add(
                after,
                a.app,
                "mediation",
                grp,
                f"{src} bidding: no bids",
                f"{src} bidding: active",
                "monetization-team",
                f"Re-synced the {src} adapter in {grp}; bids are back.",
                15.0,
            )
        elif a.type == "traffic_shift_low_tier":
            extra = int(a.params["extra_installs_per_day"])
            add(
                a.start,
                a.app,
                "campaign",
                a.scope.campaign,
                "geo: default targeting",
                f"geo: + {', '.join(a.scope.countries or [])}",
                "ua-team",
                f"Campaign {a.scope.campaign}: added {', '.join(a.scope.countries or [])} "
                f"to targeting and raised the daily budget to buy ~{extra} more installs per day.",
                10.0,
            )
            add(
                after,
                a.app,
                "campaign",
                a.scope.campaign,
                "geo: expanded",
                "geo: default targeting",
                "ua-team",
                f"Campaign {a.scope.campaign}: geo expansion rolled back.",
                10.0,
            )
        elif a.type == "floor_too_high":
            fmt = a.scope.format
            tier = cfg.countries[a.scope.countries[0]].tier
            old = round(cfg.formats[fmt].ecpm[tier] * 0.5, 2)
            new = round(old * 3.2, 2)
            unit = f"{app.short}_{cfg.formats[fmt].short}_main"
            countries = ", ".join(a.scope.countries or [])
            add(
                a.start,
                a.app,
                "floor",
                unit,
                f"${old:.2f}",
                f"${new:.2f}",
                "monetization-team",
                f"Raised the eCPM floor of {unit} for {countries} from ${old:.2f} to ${new:.2f}.",
                11.0,
            )
            add(
                after,
                a.app,
                "floor",
                unit,
                f"${new:.2f}",
                f"${old:.2f}",
                "monetization-team",
                f"Restored the eCPM floor of {unit} for {countries} to ${old:.2f}.",
                16.0,
            )
        elif a.type == "serving_restriction":
            add(
                a.start,
                a.app,
                "policy",
                app.admob_app_id,
                "ad serving: normal",
                "ad serving: limited",
                "admob-policy-center",
                f"AdMob placed limited ad serving on {app.name} while it reviews invalid traffic.",
                6.0,
            )
            add(
                after,
                a.app,
                "policy",
                app.admob_app_id,
                "ad serving: limited",
                "ad serving: normal",
                "admob-policy-center",
                f"Limited ad serving lifted for {app.name}.",
                6.0,
            )
        elif a.type == "interstitial_frequency":
            exp_id = a.evidence_docs[0].removeprefix("experiment_card_")
            add(
                a.start,
                a.app,
                "experiment",
                exp_id,
                "interstitial: every 3 levels",
                "interstitial: every 2 levels",
                "product-team",
                f"Rolled out {exp_id} to 100% of {app.name} users: an interstitial "
                "after every 2 levels instead of 3.",
                9.5,
            )
            add(
                after,
                a.app,
                "experiment",
                exp_id,
                "interstitial: every 2 levels",
                "interstitial: every 3 levels",
                "product-team",
                f"Rolled back {exp_id} on {app.name} after D1 retention dropped.",
                9.5,
            )

    # Routine changes with no effect on the data: the copilot must not blame them.
    kinds = ["floor", "campaign", "mediation", "experiment"]
    for i in range(24):
        app = cfg.apps[int(rng.integers(len(cfg.apps)))]
        d = cfg.start_date + timedelta(days=int(rng.integers(cfg.days)))
        kind = kinds[i % len(kinds)]
        fmt = list(app.formats)[int(rng.integers(len(app.formats)))]
        unit = f"{app.short}_{cfg.formats[fmt].short}_main"
        if kind == "floor":
            country = list(cfg.countries)[int(rng.integers(len(cfg.countries)))]
            old = round(cfg.formats[fmt].ecpm[cfg.countries[country].tier] * 0.4, 2)
            new = round(old * 1.05, 2)
            add(
                d,
                app.app_id,
                kind,
                unit,
                f"${old:.2f}",
                f"${new:.2f}",
                "monetization-team",
                f"Small floor adjustment on {unit} for {country}: ${old:.2f} -> ${new:.2f}.",
                14.0,
            )
        elif kind == "campaign":
            camp = [
                c
                for c in w.campaigns
                if c.app_idx == cfg.apps.index(app) and c.channel != "organic"
            ]
            c = camp[int(rng.integers(len(camp)))].campaign_id
            add(
                d,
                app.app_id,
                kind,
                c,
                "budget: baseline",
                "budget: +10%",
                "ua-team",
                f"Campaign {c}: daily budget +10% for steady scaling.",
                10.0,
            )
        elif kind == "mediation":
            src = list(cfg.ad_sources)[int(rng.integers(len(cfg.ad_sources)))]
            add(
                d,
                app.app_id,
                kind,
                f"{app.short}_{cfg.formats[fmt].short}_T2",
                "waterfall: 4 lines",
                "waterfall: 5 lines",
                "monetization-team",
                f"Added a waterfall line for {cfg.ad_sources[src].name} "
                f"in {app.short}_{cfg.formats[fmt].short}_T2.",
                13.0,
            )
        else:
            add(
                d,
                app.app_id,
                kind,
                f"EXP-1{i:02d}",
                "off",
                "5% of new users",
                "product-team",
                f"Started EXP-1{i:02d} (UI copy test on the store page) "
                f"for 5% of new users of {app.name}.",
                9.0,
            )

    rows.sort(key=lambda r: (r["changed_at"], r["app_id"] or "", r["entity"]))
    for i, r in enumerate(rows, start=1):
        r["change_id"] = f"CHG-{i:04d}"
    cols = [
        "change_id",
        "changed_at",
        "app_id",
        "change_type",
        "entity",
        "old_value",
        "new_value",
        "author",
        "description",
    ]
    return pa.Table.from_pylist([{c: r[c] for c in cols} for r in rows])


def crash_daily(w: World, rng: np.random.Generator) -> pa.Table:
    cfg = w.cfg
    ud_app = w.u_app[w.ud_user]
    key = (ud_app.astype(np.int64) * cfg.days + w.ud_day) * len(w.versions) + w.ud_version
    keys, users = np.unique(key, return_counts=True)
    version = keys % len(w.versions)
    day = (keys // len(w.versions)) % cfg.days
    app_idx = keys // len(w.versions) // cfg.days
    base = np.full(len(keys), cfg.crash_free_rate)
    for i, (a, v) in enumerate(zip(app_idx, version, strict=True)):
        broken = w.effects.crash_free_rate(cfg.apps[a].app_id, w.versions[v])
        if broken is not None:
            base[i] = broken
    sd = 0.12 / np.sqrt(users)  # fewer users, noisier rate
    rate = np.clip(base + rng.normal(0, sd), 0.9, 1.0)
    return pa.table(
        {
            "date": pa.array([cfg.start_date + timedelta(days=int(d)) for d in day]),
            "app_id": pa.array([cfg.apps[a].app_id for a in app_idx]),
            "app_version": pa.array(w.versions[version], type=pa.string()),
            "users": pa.array(users),
            "crash_free_users_rate": pa.array(np.round(rate, 5)),
        }
    )


def _review_pools(raw_dir: Path) -> dict[str, dict[str, list[tuple[str, str]]]] | None:
    reviews = raw_dir / "play_store" / "googleplaystore_user_reviews.csv"
    apps = raw_dir / "play_store" / "googleplaystore.csv"
    if not (reviews.exists() and apps.exists()):
        return None
    with apps.open(encoding="utf-8", newline="") as fh:
        category = {r["App"]: r["Category"] for r in csv.DictReader(fh)}
    pools: dict[str, dict[str, list[tuple[str, str]]]] = {
        group: {k: [] for k in ("positive", "neutral", "negative", "ads", "broken")}
        for group in ("game", "tool")
    }
    with reviews.open(encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            text = (r["Translated_Review"] or "").strip()
            if not text or text == "nan" or len(text) < 12:
                continue
            cat = category.get(r["App"], "")
            group = (
                "game" if cat in {"GAME", "FAMILY"} else "tool" if cat in QR_CATEGORIES else None
            )
            if group is None:
                continue
            item = (text, r["App"])
            sentiment = r["Sentiment"].lower()
            if sentiment == "negative" and ADS_RE.search(text):
                pools[group]["ads"].append(item)
            elif sentiment == "negative" and BROKEN_RE.search(text):
                pools[group]["broken"].append(item)
            elif sentiment in ("positive", "neutral", "negative"):
                pools[group][sentiment].append(item)
    return pools


def reviews(w: World, rng: np.random.Generator, raw_dir: Path) -> tuple[pa.Table, str]:
    """Store reviews per app and day; text comes from real Play Store reviews when downloaded."""
    cfg = w.cfg
    pools = _review_pools(raw_dir)
    source = REVIEW_DATASET if pools else "built-in templates (dataset not downloaded)"
    ud_app = w.u_app[w.ud_user]
    rows = []
    for a_idx, app in enumerate(cfg.apps):
        group = "tool" if app.genre == "utility" else "game"
        pool = (
            pools[group]
            if pools
            else {k: [(t, "template") for t in v] for k, v in FALLBACK_REVIEWS.items()}
        )
        for day in range(cfg.days):
            sel = np.nonzero((ud_app == a_idx) & (w.ud_day == day))[0]
            n = int(rng.poisson(len(sel) * cfg.reviews_per_dau))
            if n == 0 or not len(sel):
                continue
            mix = {"positive": 0.6, "neutral": 0.15, "negative": 0.17, "ads": 0.05, "broken": 0.03}
            if w.effects.active(("sdk_broken",), app.app_id, day):
                mix = {
                    "positive": 0.35,
                    "neutral": 0.1,
                    "negative": 0.1,
                    "ads": 0.05,
                    "broken": 0.4,
                }
            if w.effects.active(("interstitial_frequency",), app.app_id, day):
                mix = {
                    "positive": 0.35,
                    "neutral": 0.1,
                    "negative": 0.1,
                    "ads": 0.42,
                    "broken": 0.03,
                }
            kinds = list(mix)
            picks = rng.choice(
                len(kinds), size=n, p=np.array(list(mix.values())) / sum(mix.values())
            )
            for j, k in enumerate(picks):
                kind = kinds[k]
                items = pool[kind] or pool["negative"]
                text, source_app = items[int(rng.integers(len(items)))]
                rating = {"positive": (4, 5), "neutral": (3, 3)}.get(kind, (1, 2))
                ud = sel[int(rng.integers(len(sel)))]
                rows.append(
                    {
                        "review_id": f"gp:{app.short}:{day:03d}:{j:03d}",
                        "app_id": app.app_id,
                        "app_version": w.versions[w.ud_version[ud]],
                        "review_date": cfg.start_date + timedelta(days=day),
                        "rating": int(rng.integers(rating[0], rating[1] + 1)),
                        "text": text,
                        "source_app": source_app,
                        "source_dataset": source,
                    }
                )
    return pa.Table.from_pylist(rows), source


def _ci(p: float, n: int) -> tuple[float, float]:
    half = 1.96 * math.sqrt(max(p * (1 - p), 1e-9) / max(n, 1))
    return round(p - half, 5), round(p + half, 5)


def experiments(w: World, rng: np.random.Generator, raw_dir: Path) -> pa.Table:
    cfg = w.cfg
    rows = []

    def add(
        exp_id,
        app_id,
        name,
        start,
        end,
        variant,
        is_control,
        users,
        metric,
        value,
        ci,
        decision,
        src,
    ):
        rows.append(
            {
                "experiment_id": exp_id,
                "app_id": app_id,
                "name": name,
                "start_date": start,
                "end_date": end,
                "variant": variant,
                "is_control": is_control,
                "users": users,
                "metric": metric,
                "value": round(value, 5),
                "ci_low": ci[0],
                "ci_high": ci[1],
                "decision": decision,
                "data_source": src,
            }
        )

    cats = raw_dir / "cookie_cats" / "cookie_cats.csv"
    if cats.exists():
        stats: dict[str, list[int]] = {}
        with cats.open(encoding="utf-8", newline="") as fh:
            for r in csv.DictReader(fh):
                s = stats.setdefault(r["version"], [0, 0, 0])
                s[0] += 1
                s[1] += r["retention_1"].upper() == "TRUE"
                s[2] += r["retention_7"].upper() == "TRUE"
        start, end = date(2026, 5, 4), date(2026, 5, 18)
        for variant, (n, d1, d7) in sorted(stats.items()):
            for metric, k in (("retention_d1", d1), ("retention_d7", d7)):
                p = k / n
                add(
                    "EXP-007",
                    "app_cats",
                    "Move the first gate from level 30 to level 40",
                    start,
                    end,
                    variant,
                    variant == "gate_30",
                    n,
                    metric,
                    p,
                    _ci(p, n),
                    "keep gate_30",
                    "cookie_cats (real A/B test, aggregated)",
                )

    for a in w.effects.anomalies:
        if a.type != "interstitial_frequency":
            continue
        exp_id = a.evidence_docs[0].removeprefix("experiment_card_")
        start, end = a.start - timedelta(days=28), a.start - timedelta(days=14)
        n = int(4_000 * cfg.scale) + 200
        lift_imps = (a.params["requests_multiplier"] - 1) * 0.55 + rng.normal(0, 0.02)
        d1_base = cfg.app(a.app).retention_d1
        d1_test = d1_base * (1 - (1 - a.params["retention_multiplier"]) * 0.35)
        for variant, control, imps, d1 in (
            ("every_3_levels", True, 5.2, d1_base),
            ("every_2_levels", False, 5.2 * (1 + lift_imps), d1_test),
        ):
            add(
                exp_id,
                a.app,
                "Interstitial after every 2 levels instead of 3",
                start,
                end,
                variant,
                control,
                n,
                "imps_per_dau",
                imps,
                (round(imps * 0.97, 3), round(imps * 1.03, 3)),
                "ship",
                "simulated",
            )
            add(
                exp_id,
                a.app,
                "Interstitial after every 2 levels instead of 3",
                start,
                end,
                variant,
                control,
                n,
                "retention_d1",
                d1,
                _ci(d1, n),
                "ship",
                "simulated",
            )
    return pa.Table.from_pylist(rows)


def reference_tables(w: World) -> dict[str, pa.Table]:
    cfg = w.cfg
    apps = pa.Table.from_pylist(
        [
            {
                "app_id": a.app_id,
                "app_name": a.name,
                "genre": a.genre,
                "bundle_id": a.bundle_id,
                "admob_app_id": a.admob_app_id,
                "aliases": "; ".join(a.aliases),
            }
            for a in cfg.apps
        ]
    )
    units, groups = [], []
    for a_idx, a in enumerate(cfg.apps):
        for f_idx, f in enumerate(cfg.formats):
            if f not in a.formats:
                continue
            units.append(
                {
                    "ad_unit_id": f"{a.admob_app_id.split('~')[0]}/"
                    f"{2_000_000_000 + a_idx * 100 + f_idx}",
                    "ad_unit_name": f"{a.short}_{cfg.formats[f].short}_main",
                    "app_id": a.app_id,
                    "format": f,
                }
            )
            for tier in cfg.tiers:
                groups.append(
                    {
                        "mediation_group": f"{a.short}_{cfg.formats[f].short}_{tier}",
                        "app_id": a.app_id,
                        "format": f,
                        "tier": tier,
                    }
                )
    sources = pa.Table.from_pylist(
        [{"ad_source_id": k, "ad_source_name": s.name} for k, s in cfg.ad_sources.items()]
    )
    campaigns = pa.Table.from_pylist(
        [
            {
                "campaign_id": c.campaign_id,
                "app_id": cfg.apps[c.app_idx].app_id,
                "channel": c.channel,
                "media_source": cfg.channels[c.channel].media_source,
                "targeting": "+".join(c.tiers),
            }
            for c in w.campaigns
        ]
    )
    countries = pa.Table.from_pylist(
        [
            {"country_code": k, "country_name": c.name, "tier": c.tier}
            for k, c in cfg.countries.items()
        ]
    )
    events = pa.Table.from_pylist(
        [
            {
                "event_date": date.fromisoformat(d),
                "country_code": c,
                "event_name": n,
                "event_type": t,
            }
            for d, c, n, t in CALENDAR_EVENTS
        ]
    )
    return {
        "apps": apps,
        "ad_units": pa.Table.from_pylist(units),
        "mediation_groups": pa.Table.from_pylist(groups),
        "ad_sources": sources,
        "campaigns": campaigns,
        "countries": countries,
        "calendar_events": events,
    }
