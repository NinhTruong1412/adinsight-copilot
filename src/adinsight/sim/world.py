"""The simulated world at user level, as numpy arrays.

Order of generation (each step uses its own random stream, so changing one step does not
reshuffle the others):

1. installs per day x country x campaign (Poisson), then one row per user;
2. active days from a power-law retention curve, sessions per active day;
3. app version per user-day from the release calendar and a logistic adoption curve;
4. ad requests per user-day x format, matched requests, split across ad sources, impressions;
5. a price for every impression (log-normal around tier x format x source x calendar).

Revenue is kept in integer micro-USD so every total is exact and the output is byte-identical
for the same seed.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

import numpy as np

from adinsight.sim.config import AnomalyCatalog, SimulationConfig
from adinsight.sim.effects import Effects, Index
from adinsight.sim.releases import Release, adoption, app_releases

SECONDS_PER_DAY = 86_400
STREAMS = (
    "installs",
    "users",
    "activity",
    "sessions",
    "requests",
    "serving",
    "prices",
    "iap",
    "cpi",
)


@dataclass(frozen=True)
class Campaign:
    campaign_id: str
    app_idx: int
    channel: str
    suffix: str
    tiers: tuple[str, ...]


@dataclass
class World:
    cfg: SimulationConfig
    index: Index
    effects: Effects
    releases: dict[str, list[Release]]
    versions: np.ndarray  # global version id -> version name
    version_app: np.ndarray  # global version id -> app index
    campaigns: list[Campaign]
    # acquisition cells: day x country x campaign with installs and CPI
    cell_day: np.ndarray
    cell_country: np.ndarray
    cell_campaign: np.ndarray
    cell_installs: np.ndarray
    cell_cpi: np.ndarray
    # users (one per install)
    u_app: np.ndarray
    u_platform: np.ndarray  # 0 android, 1 ios
    u_country: np.ndarray
    u_campaign: np.ndarray
    u_install_day: np.ndarray
    u_install_sec: np.ndarray
    u_cpi: np.ndarray
    u_pseudo_id: np.ndarray
    # user-days
    ud_user: np.ndarray
    ud_day: np.ndarray
    ud_sessions: np.ndarray
    ud_version: np.ndarray  # global version id
    ud_session_offset: np.ndarray
    # sessions
    s_ud: np.ndarray
    s_start: np.ndarray
    s_duration: np.ndarray
    s_number: np.ndarray  # ga_session_number, per user
    # ad rows: user-day x format x serving restriction
    ar_ud: np.ndarray
    ar_fmt: np.ndarray
    ar_restricted: np.ndarray
    ar_requests: np.ndarray
    ar_matched: np.ndarray
    # per ad row and ad source
    src_matched: np.ndarray
    src_imps: np.ndarray
    src_clicks: np.ndarray
    src_earn_micros: np.ndarray
    # impressions
    imp_row: np.ndarray
    imp_src: np.ndarray
    imp_micros: np.ndarray
    imp_sec: np.ndarray
    imp_session: np.ndarray
    # in-app purchases (at most one per user-day)
    iap_ud: np.ndarray
    iap_price_micros: np.ndarray
    iap_product: np.ndarray
    iap_sec: np.ndarray

    def day_date(self, day: int):
        return self.cfg.start_date + timedelta(days=int(day))


def _campaigns(cfg: SimulationConfig) -> list[Campaign]:
    out = []
    for i, app in enumerate(cfg.apps):
        out.append(Campaign(f"{app.short}_organic", i, "organic", "organic", ("T1", "T2", "T3")))
        for channel in app.paid_channels:
            for suffix, camp in cfg.campaigns.items():
                cid = cfg.campaign_id(app.app_id, channel, suffix)
                out.append(Campaign(cid, i, channel, suffix, tuple(camp.tiers)))
    return out


def _install_weights(cfg: SimulationConfig, app_idx: int, camps: list[Campaign], tiers: np.ndarray):
    """(campaigns, countries) share of an app's installs."""
    app = cfg.apps[app_idx]
    organic = cfg.channels["organic"].share
    paid_total = sum(cfg.channels[c].share for c in app.paid_channels)
    w = np.zeros((len(camps), len(tiers)))
    for k, camp in enumerate(camps):
        if camp.channel == "organic":
            w[k] = organic
            continue
        ch_share = cfg.channels[camp.channel].share * (1 - organic) / paid_total
        for c, tier in enumerate(tiers):
            eligible = [s for s, cc in cfg.campaigns.items() if tier in cc.tiers]
            if tier in camp.tiers:
                total = sum(cfg.campaigns[s].weight for s in eligible)
                w[k, c] = ch_share * cfg.campaigns[camp.suffix].weight / total
    return w


def _pseudo_ids(rng: np.random.Generator, n: int) -> np.ndarray:
    hi = rng.integers(0, 2**63, size=n, dtype=np.int64)
    lo = rng.integers(0, 2**63, size=n, dtype=np.int64)
    return np.array([f"{a:016X}{b:016X}" for a, b in zip(hi, lo, strict=True)], dtype=object)


def build_world(cfg: SimulationConfig, catalog: AnomalyCatalog) -> World:
    idx = Index.from_config(cfg)
    fx = Effects(cfg, catalog, idx)
    rng = {name: np.random.default_rng([cfg.seed, i]) for i, name in enumerate(STREAMS)}
    n_days, warmup = cfg.days, cfg.warmup_days
    total_days = warmup + n_days  # generation axis: index i is window day i - warmup
    dates = [cfg.start_date + timedelta(days=d) for d in range(n_days)]
    dow_all = np.array(
        [(cfg.start_date + timedelta(days=d)).weekday() for d in range(-warmup, n_days)]
    )
    dow = dow_all[warmup:]

    c_tier = np.array([cfg.countries[c].tier for c in idx.countries])
    c_weight = np.array([cfg.countries[c].weight for c in idx.countries])
    c_share = np.array([cfg.tiers[t].install_share for t in c_tier]) * c_weight
    c_tier_idx = np.array([int(t[1]) - 1 for t in c_tier])

    # --- 1. installs and users -------------------------------------------------------
    campaigns = _campaigns(cfg)
    camp_index = {c.campaign_id: k for k, c in enumerate(campaigns)}
    cells_day, cells_country, cells_camp, cells_n, cells_cpi = [], [], [], [], []
    for a_idx, app in enumerate(cfg.apps):
        camps = [c for c in campaigns if c.app_idx == a_idx]
        w = _install_weights(cfg, a_idx, camps, c_tier)  # (K, C)
        volume = (
            app.installs_per_day
            * cfg.scale
            * np.array(cfg.weekday_installs)[dow_all]
            * (1 + 0.001 * np.arange(total_days))
        )
        mean = volume[:, None, None] * (c_share[None, :, None] * w.T[None, :, :])  # (D, C, K)
        for k, camp in enumerate(camps):
            for anomaly, lo, hi in fx.extra_installs(a_idx, camp.campaign_id):
                scope = [idx.countries.index(c) for c in anomaly.scope.countries or idx.countries]
                cw = c_weight[scope] / c_weight[scope].sum()
                extra = anomaly.params["extra_installs_per_day"] * cfg.scale
                mean[warmup + lo : warmup + hi + 1, scope, k] += extra * cw
        n = rng["installs"].poisson(mean)
        dd, cc, kk = np.nonzero(n)
        n_cell = n[dd, cc, kk]
        dd = dd - warmup  # window days; negative during the warm-up
        k_global = np.array([camp_index[camps[k].campaign_id] for k in range(len(camps))])[kk]
        channel_factor = np.array([cfg.channels[c.channel].cpi_factor for c in camps])[kk]
        tier_cpi = np.array([cfg.tiers[t].cpi for t in c_tier])[cc]
        noise = rng["cpi"].lognormal(-(cfg.cpi_sigma**2) / 2, cfg.cpi_sigma, size=len(dd))
        cid = np.array([camps[k].campaign_id for k in range(len(camps))], dtype=object)[kk]
        cpi = tier_cpi * channel_factor * noise * fx.cpi_multiplier(cid, dd)
        cells_day.append(dd)
        cells_country.append(cc)
        cells_camp.append(k_global)
        cells_n.append(n_cell)
        cells_cpi.append(cpi)
    cell_day = np.concatenate(cells_day)
    cell_country = np.concatenate(cells_country)
    cell_campaign = np.concatenate(cells_camp)
    cell_installs = np.concatenate(cells_n)
    cell_cpi = np.round(np.concatenate(cells_cpi), 4)

    cell_of_user = np.repeat(np.arange(len(cell_day)), cell_installs)
    n_users = len(cell_of_user)  # every install, warm-up included
    camp_app = np.array([c.app_idx for c in campaigns])
    u_campaign = cell_campaign[cell_of_user]
    u_app = camp_app[u_campaign]
    u_country = cell_country[cell_of_user]
    u_install_day = cell_day[cell_of_user]
    u_cpi = cell_cpi[cell_of_user]
    android_share = np.array([a.platforms.get("android", 0.0) for a in cfg.apps])
    r_users = rng["users"]
    u_platform = (r_users.random(n_users) >= android_share[u_app]).astype(np.int8)
    u_install_sec = r_users.integers(0, SECONDS_PER_DAY - 3_600, size=n_users)
    u_update = r_users.random(n_users)

    # --- 2. activity and sessions ------------------------------------------------------
    # Only days inside the window are drawn: a user installed in the warm-up is first seen on
    # the first window day they come back.
    d1 = np.array([a.retention_d1 for a in cfg.apps])[u_app]
    decay = np.array([a.retention_decay for a in cfg.apps])[u_app]
    r_act = rng["activity"]
    parts_user, parts_day = [], []
    for off in range(total_days):
        day_all = u_install_day + off
        alive = np.nonzero((day_all >= 0) & (day_all < n_days))[0]
        if off == 0:
            active = alive
        else:
            day = day_all[alive]
            p = d1[alive] * off ** -decay[alive] * np.exp(-(off - 1) / cfg.retention_tail_days)
            p = p * fx.retention_multiplier(u_app[alive], day)
            active = alive[r_act.random(len(alive)) < np.minimum(p, 1.0)]
        parts_user.append(active)
        parts_day.append(u_install_day[active] + off)
    ud_user = np.concatenate(parts_user)
    ud_day = np.concatenate(parts_day)

    # Keep users installed in the window or seen in it; renumber them.
    keep_user = u_install_day >= 0
    keep_user[ud_user] = True
    new_id = np.cumsum(keep_user) - 1
    ud_user = new_id[ud_user]
    u_app, u_country, u_campaign = u_app[keep_user], u_country[keep_user], u_campaign[keep_user]
    u_install_day, u_cpi = u_install_day[keep_user], u_cpi[keep_user]
    u_platform, u_install_sec = u_platform[keep_user], u_install_sec[keep_user]
    u_update = u_update[keep_user]
    u_pseudo_id = _pseudo_ids(r_users, int(keep_user.sum()))
    order = np.lexsort((ud_user, ud_day))
    ud_user, ud_day = ud_user[order], ud_day[order]
    n_ud = len(ud_user)
    ud_app = u_app[ud_user]

    sessions_mean = np.array([a.sessions_mean for a in cfg.apps])[ud_app]
    r_ses = rng["sessions"]
    ud_sessions = 1 + r_ses.poisson(sessions_mean - 1)
    ud_session_offset = np.concatenate([[0], np.cumsum(ud_sessions)[:-1]])
    s_ud = np.repeat(np.arange(n_ud), ud_sessions)
    is_install_day = ud_day == u_install_day[ud_user]
    lo = np.where(is_install_day, u_install_sec[ud_user], 0)[s_ud]
    s_start = (lo + r_ses.random(len(s_ud)) * (SECONDS_PER_DAY - 1_800 - lo)).astype(np.int64)
    s_order = np.lexsort((s_start, s_ud))
    s_start = s_start[s_order]
    first = ud_session_offset[is_install_day]
    s_start[first] = u_install_sec[ud_user[is_install_day]]
    s_duration = np.clip(r_ses.lognormal(np.log(200), 0.7, size=len(s_ud)), 10, 1_700).astype(
        np.int64
    )
    s_user = ud_user[s_ud]
    by_user = np.lexsort((s_start, ud_day[s_ud], s_user))
    run_start = np.r_[True, s_user[by_user][1:] != s_user[by_user][:-1]]
    group_start = np.maximum.accumulate(np.where(run_start, np.arange(len(by_user)), 0))
    s_number = np.empty(len(s_ud), dtype=np.int64)
    s_number[by_user] = np.arange(len(by_user)) - group_start + 1

    # --- 3. versions -------------------------------------------------------------------
    releases = {app.app_id: app_releases(cfg, app, catalog) for app in cfg.apps}
    versions, version_app, ud_version = [], [], np.zeros(n_ud, dtype=np.int64)
    for a_idx, app in enumerate(cfg.apps):
        rel = releases[app.app_id]
        base = len(versions)
        versions += [r.version for r in rel]
        version_app += [a_idx] * len(rel)
        rows = np.nonzero(ud_app == a_idx)[0]
        users = ud_user[rows]
        v = np.zeros(len(rows), dtype=np.int64)
        for k in range(1, len(rel)):
            since = ud_day[rows] - rel[k].day
            adopted = adoption(since, cfg.release_adoption_days) > u_update[users]
            has = (since >= 0) & (adopted | (u_install_day[users] >= rel[k].day))
            v = np.where(has, k, v)
        ud_version[rows] = base + v
    versions_arr = np.array(versions, dtype=object)
    version_app_arr = np.array(version_app)

    # --- 4. ad requests, matched, impressions -------------------------------------------
    r_req = rng["requests"]
    fmt_names = idx.formats
    ar_ud_parts, ar_fmt_parts, ar_req_parts = [], [], []
    for f_idx, fmt in enumerate(fmt_names):
        rps = np.array([a.formats.get(fmt, 0.0) for a in cfg.apps])[ud_app]
        rows = np.nonzero(rps > 0)[0]
        if not len(rows):
            continue
        lam = ud_sessions[rows] * rps[rows]
        lam = lam * fx.requests_multiplier(ud_app[rows], ud_day[rows], np.full(len(rows), f_idx))
        req = r_req.poisson(lam)
        keep = req > 0
        ar_ud_parts.append(rows[keep])
        ar_fmt_parts.append(np.full(keep.sum(), f_idx, dtype=np.int8))
        ar_req_parts.append(req[keep])
    ar_ud = np.concatenate(ar_ud_parts)
    ar_fmt = np.concatenate(ar_fmt_parts)
    ar_req = np.concatenate(ar_req_parts).astype(np.int64)

    # serving restriction: part of the requests move to a restricted row
    r_srv = rng["serving"]
    share = fx.restricted_share(ud_app[ar_ud], ud_day[ar_ud])
    n_restricted = r_srv.binomial(ar_req, share)
    moved = np.nonzero(n_restricted)[0]
    ar_restricted = np.r_[np.zeros(len(ar_ud), dtype=np.int8), np.ones(len(moved), dtype=np.int8)]
    ar_req = np.r_[ar_req - n_restricted, n_restricted[moved]]
    ar_ud = np.r_[ar_ud, ar_ud[moved]]
    ar_fmt = np.r_[ar_fmt, ar_fmt[moved]]
    keep = ar_req > 0
    ar_ud, ar_fmt, ar_req, ar_restricted = (
        ar_ud[keep],
        ar_fmt[keep],
        ar_req[keep],
        ar_restricted[keep],
    )
    order = np.lexsort((ar_restricted, ar_fmt, ar_ud))
    ar_ud, ar_fmt, ar_req, ar_restricted = (
        ar_ud[order],
        ar_fmt[order],
        ar_req[order],
        ar_restricted[order],
    )

    row_app = ud_app[ar_ud]
    row_day = ud_day[ar_ud]
    row_country = u_country[ud_user[ar_ud]]
    row_tier = c_tier_idx[row_country]
    restricted = ar_restricted == 1
    fill_tbl = np.array([[cfg.formats[f].fill[t] for t in ("T1", "T2", "T3")] for f in fmt_names])
    restr_fill, restr_ecpm = fx.restricted_params(row_app, row_day)
    p_fill = fill_tbl[ar_fmt, row_tier] * fx.fill_multiplier(row_app, row_day, row_country, ar_fmt)
    p_fill = np.where(restricted, p_fill * restr_fill, p_fill)
    ar_matched = r_req.binomial(ar_req, np.clip(p_fill, 0, 1))

    src_names = idx.sources
    share_tbl = np.array(
        [[cfg.ad_sources[s].share.get(f, 0.0) for s in src_names] for f in fmt_names]
    )
    pvals = share_tbl[ar_fmt].copy()
    pvals[fx.removed_sources(row_app, row_day, row_country, ar_fmt)] = 0.0
    pvals /= pvals.sum(axis=1, keepdims=True)
    src_matched = r_req.multinomial(ar_matched, pvals).astype(np.int64)

    show_tbl = np.array([cfg.formats[f].show_rate for f in fmt_names])
    row_version = versions_arr[ud_version[ar_ud]]
    p_show = show_tbl[ar_fmt] * fx.show_multiplier(row_app, row_version)
    src_imps = r_req.binomial(src_matched, p_show[:, None])
    ctr_tbl = np.array([cfg.formats[f].ctr for f in fmt_names])
    src_clicks = r_req.binomial(src_imps, ctr_tbl[ar_fmt][:, None])

    # --- 5. prices -----------------------------------------------------------------------
    ecpm_tbl = np.array([[cfg.formats[f].ecpm[t] for t in ("T1", "T2", "T3")] for f in fmt_names])
    c_factor = np.array([cfg.countries[c].ecpm_factor for c in idx.countries])
    a_factor = np.array([a.ecpm_factor for a in cfg.apps])
    s_factor = np.array([cfg.ad_sources[s].ecpm_factor for s in src_names])
    day_factor = np.array(cfg.weekday_ecpm)[dow] * _month_edge(cfg, dates)
    row_ecpm = (
        ecpm_tbl[ar_fmt, row_tier]
        * c_factor[row_country]
        * a_factor[row_app]
        * day_factor[row_day]
        * fx.ecpm_multiplier(row_app, row_day, row_country, ar_fmt)
    )
    row_ecpm = np.where(restricted, row_ecpm * restr_ecpm, row_ecpm)
    mean_ecpm = row_ecpm[:, None] * s_factor[None, :]

    n_src = len(src_names)
    flat = src_imps.ravel()
    rep = np.repeat(np.arange(flat.size), flat)
    r_price = rng["prices"]
    sigma = cfg.ecpm_sigma
    price = (
        mean_ecpm.ravel()[rep] * 1_000 * r_price.lognormal(-(sigma**2) / 2, sigma, size=rep.size)
    )
    imp_micros = np.maximum(np.rint(price), 1).astype(np.int64)
    src_earn_micros = (
        np.rint(np.bincount(rep, weights=imp_micros, minlength=flat.size))
        .astype(np.int64)
        .reshape(src_imps.shape)
    )
    imp_row = rep // n_src
    imp_src = (rep % n_src).astype(np.int8)
    imp_ud = ar_ud[imp_row]
    k = np.floor(r_price.random(rep.size) * ud_sessions[imp_ud]).astype(np.int64)
    imp_session = ud_session_offset[imp_ud] + k
    offset = r_price.random(rep.size) * s_duration[imp_session]
    imp_sec = np.minimum(s_start[imp_session] + offset.astype(np.int64), SECONDS_PER_DAY - 1)

    # --- in-app purchases ----------------------------------------------------------------
    r_iap = rng["iap"]
    tier_mult = np.array([2.0, 1.0, 0.5])[c_tier_idx[u_country[ud_user]]]
    p_iap = np.array([a.iap_rate for a in cfg.apps])[ud_app] * tier_mult
    iap_ud = np.nonzero(r_iap.random(n_ud) < p_iap)[0]
    weights = np.array(cfg.iap_price_weights) / sum(cfg.iap_price_weights)
    iap_product = r_iap.choice(len(cfg.iap_prices), size=len(iap_ud), p=weights)
    iap_price_micros = np.rint(np.array(cfg.iap_prices)[iap_product] * 1e6).astype(np.int64)
    pick = ud_session_offset[iap_ud] + np.floor(
        r_iap.random(len(iap_ud)) * ud_sessions[iap_ud]
    ).astype(np.int64)
    iap_sec = np.minimum(s_start[pick] + s_duration[pick] // 2, SECONDS_PER_DAY - 1)

    return World(
        cfg=cfg,
        index=idx,
        effects=fx,
        releases=releases,
        versions=versions_arr,
        version_app=version_app_arr,
        campaigns=campaigns,
        cell_day=cell_day,
        cell_country=cell_country,
        cell_campaign=cell_campaign,
        cell_installs=cell_installs,
        cell_cpi=cell_cpi,
        u_app=u_app,
        u_platform=u_platform,
        u_country=u_country,
        u_campaign=u_campaign,
        u_install_day=u_install_day,
        u_install_sec=u_install_sec,
        u_cpi=u_cpi,
        u_pseudo_id=u_pseudo_id,
        ud_user=ud_user,
        ud_day=ud_day,
        ud_sessions=ud_sessions,
        ud_version=ud_version,
        ud_session_offset=ud_session_offset,
        s_ud=s_ud,
        s_start=s_start,
        s_duration=s_duration,
        s_number=s_number,
        ar_ud=ar_ud,
        ar_fmt=ar_fmt,
        ar_restricted=ar_restricted,
        ar_requests=ar_req,
        ar_matched=ar_matched,
        src_matched=src_matched,
        src_imps=src_imps,
        src_clicks=src_clicks,
        src_earn_micros=src_earn_micros,
        imp_row=imp_row,
        imp_src=imp_src,
        imp_micros=imp_micros,
        imp_sec=imp_sec,
        imp_session=imp_session,
        iap_ud=iap_ud,
        iap_price_micros=iap_price_micros,
        iap_product=iap_product,
        iap_sec=iap_sec,
    )


def _month_edge(cfg: SimulationConfig, dates) -> np.ndarray:
    edge = cfg.month_edge
    out = np.ones(len(dates))
    for i, d in enumerate(dates):
        next_month = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
        days_left = (next_month - d).days
        if d.day <= edge.start_days:
            out[i] = edge.start_factor
        elif days_left <= edge.end_days:
            out[i] = edge.end_factor
    return out
