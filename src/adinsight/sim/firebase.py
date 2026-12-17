"""Firebase / GA4 BigQuery export: one `events_YYYYMMDD` table per app (Firebase project) and day.

Columns follow the export schema (a subset): `event_params` is an array of key/value structs,
`geo.country` holds the country name, `app_info.version` the app version.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from adinsight.sim.world import World

VALUE_TYPE = pa.struct(
    [
        ("string_value", pa.string()),
        ("int_value", pa.int64()),
        ("float_value", pa.float64()),
        ("double_value", pa.float64()),
    ]
)
PARAM_TYPE = pa.struct([("key", pa.string()), ("value", VALUE_TYPE)])
SCHEMA = pa.schema(
    [
        ("event_date", pa.string()),
        ("event_timestamp", pa.int64()),
        ("event_name", pa.string()),
        ("event_params", pa.list_(PARAM_TYPE)),
        ("user_pseudo_id", pa.string()),
        ("user_first_touch_timestamp", pa.int64()),
        ("platform", pa.string()),
        ("app_info", pa.struct([("id", pa.string()), ("version", pa.string())])),
        ("geo", pa.struct([("country", pa.string())])),
        (
            "traffic_source",
            pa.struct([("name", pa.string()), ("medium", pa.string()), ("source", pa.string())]),
        ),
    ]
)
PLATFORMS = np.array(["ANDROID", "IOS"], dtype=object)
AD_FORMAT_LABEL = {
    "banner": "Banner",
    "interstitial": "Interstitial",
    "rewarded": "Rewarded",
    "app_open": "App open",
}


def _params(n: int, spec: list[tuple[str, str, np.ndarray]]) -> pa.Array:
    """Build `event_params` for n events that all carry the same keys.

    spec: (key, kind, values) with kind in {"string", "int", "double"}.
    """
    m = len(spec)
    if n == 0:
        return pa.array([], type=pa.list_(PARAM_TYPE))
    keys = np.tile(np.array([k for k, _, _ in spec], dtype=object), n)
    cols = {kind: np.empty(n * m, dtype=object) for kind in ("string", "int", "double")}
    masks = {kind: np.ones(n * m, dtype=bool) for kind in cols}
    for j, (_, kind, values) in enumerate(spec):
        cols[kind][j::m] = values
        masks[kind][j::m] = False
    string_value = pa.array(cols["string"], type=pa.string(), mask=masks["string"])
    int_value = pa.array(
        np.where(masks["int"], 0, cols["int"]).astype(np.int64), type=pa.int64(), mask=masks["int"]
    )
    double_value = pa.array(
        np.where(masks["double"], 0.0, cols["double"]).astype(np.float64),
        type=pa.float64(),
        mask=masks["double"],
    )
    float_value = pa.nulls(n * m, type=pa.float64())
    value = pa.StructArray.from_arrays(
        [string_value, int_value, float_value, double_value],
        fields=list(VALUE_TYPE),
    )
    param = pa.StructArray.from_arrays(
        [pa.array(keys, type=pa.string()), value], fields=list(PARAM_TYPE)
    )
    offsets = pa.array(np.arange(0, n * m + 1, m, dtype=np.int32))
    return pa.ListArray.from_arrays(offsets, param)


class FirebaseWriter:
    def __init__(self, world: World) -> None:
        w = self.w = world
        cfg = w.cfg
        self.day0 = datetime.combine(cfg.start_date, datetime.min.time(), tzinfo=UTC)
        self.n_days = cfg.days
        ud_app = w.u_app[w.ud_user]
        # (app, day) group boundaries for every event source
        # first_open only for installs inside the window (warm-up users have none)
        self.users_by = self._groups(
            np.where(w.u_install_day >= 0, w.u_app * self.n_days + w.u_install_day, -1)
        )
        self.sessions_by = self._groups(ud_app[w.s_ud] * self.n_days + w.ud_day[w.s_ud])
        imp_ud = w.ar_ud[w.imp_row]
        self.imp_ud = imp_ud
        self.imps_by = self._groups(ud_app[imp_ud] * self.n_days + w.ud_day[imp_ud])
        self.iap_by = self._groups(ud_app[w.iap_ud] * self.n_days + w.ud_day[w.iap_ud])
        # app_update: version differs from the user's previous active day
        by_user = np.lexsort((w.ud_day, w.ud_user))
        same_user = np.r_[False, w.ud_user[by_user][1:] == w.ud_user[by_user][:-1]]
        changed = same_user & np.r_[False, np.diff(w.ud_version[by_user]) != 0]
        self.upd_ud = by_user[changed]
        self.upd_prev = w.ud_version[by_user[np.nonzero(changed)[0] - 1]]
        self.upd_by = self._groups(ud_app[self.upd_ud] * self.n_days + w.ud_day[self.upd_ud])
        self.ad_unit_name = {
            (a.app_id, f): f"{a.short}_{cfg.formats[f].short}_main"
            for a in cfg.apps
            for f in a.formats
        }

    def _groups(self, key: np.ndarray):
        order = np.argsort(key, kind="stable")
        sorted_key = key[order]
        return order, sorted_key

    @staticmethod
    def _select(groups, key: int) -> np.ndarray:
        order, sorted_key = groups
        lo, hi = np.searchsorted(sorted_key, [key, key + 1])
        return order[lo:hi]

    def _ts(self, day: int, sec: np.ndarray, salt: np.ndarray) -> np.ndarray:
        base = int((self.day0 + timedelta(days=day)).timestamp())
        return (base + sec.astype(np.int64)) * 1_000_000 + (salt % 1_000_000)

    def _common(self, users: np.ndarray, version_ids: np.ndarray, day: int, n: int):
        w, cfg = self.w, self.w.cfg
        app = cfg.apps[w.u_app[users[0]]] if n else None
        first_touch = self._first_touch(users)
        camp = [w.campaigns[c] for c in w.u_campaign[users]]
        names = np.array([c.campaign_id for c in camp], dtype=object)
        sources = np.array([cfg.channels[c.channel].media_source for c in camp], dtype=object)
        mediums = np.array(
            ["organic" if c.channel == "organic" else "cpc" for c in camp], dtype=object
        )
        country_names = np.array([cfg.countries[c].name for c in w.index.countries], dtype=object)
        return {
            "event_date": pa.array([(self.day0 + timedelta(days=day)).strftime("%Y%m%d")] * n),
            "user_pseudo_id": pa.array(w.u_pseudo_id[users], type=pa.string()),
            "user_first_touch_timestamp": pa.array(first_touch, type=pa.int64()),
            "platform": pa.array(PLATFORMS[w.u_platform[users]], type=pa.string()),
            "app_info": pa.StructArray.from_arrays(
                [
                    pa.array([app.bundle_id if app else ""] * n, type=pa.string()),
                    pa.array(w.versions[version_ids], type=pa.string()),
                ],
                names=["id", "version"],
            ),
            "geo": pa.StructArray.from_arrays(
                [pa.array(country_names[w.u_country[users]], type=pa.string())], names=["country"]
            ),
            "traffic_source": pa.StructArray.from_arrays(
                [pa.array(names), pa.array(mediums), pa.array(sources)],
                names=["name", "medium", "source"],
            ),
        }

    def _first_touch(self, users: np.ndarray) -> np.ndarray:
        w = self.w
        return self._ts_multi(w.u_install_day[users], w.u_install_sec[users])

    def _ts_multi(self, days: np.ndarray, sec: np.ndarray) -> np.ndarray:
        base = int(self.day0.timestamp())
        return (base + days.astype(np.int64) * 86_400 + sec.astype(np.int64)) * 1_000_000

    def _table(self, name: str, ts, params, common) -> pa.Table:
        n = len(ts)
        cols = {
            "event_date": common["event_date"],
            "event_timestamp": pa.array(ts, type=pa.int64()),
            "event_name": pa.array([name] * n, type=pa.string()),
            "event_params": params,
            **{k: v for k, v in common.items() if k != "event_date"},
        }
        return pa.Table.from_pydict(cols, schema=SCHEMA)

    def day_table(self, app_idx: int, day: int) -> pa.Table:
        w, cfg = self.w, self.w.cfg
        key = app_idx * self.n_days + day
        app = cfg.apps[app_idx]
        tables = []

        # first_open
        users = self._select(self.users_by, key)
        if len(users):
            ts = self._ts(day, w.u_install_sec[users], users)
            ud_of = self._ud_lookup(users, day)
            params = _params(
                len(users),
                [
                    ("ga_session_id", "int", ts // 1_000_000),
                    ("previous_first_open_count", "int", np.zeros(len(users), dtype=np.int64)),
                ],
            )
            tables.append(
                self._table(
                    "first_open",
                    ts,
                    params,
                    self._common(users, w.ud_version[ud_of], day, len(users)),
                )
            )

        # session_start and user_engagement
        sess = self._select(self.sessions_by, key)
        if len(sess):
            uds = w.s_ud[sess]
            users = w.ud_user[uds]
            common = self._common(users, w.ud_version[uds], day, len(sess))
            start_ts = self._ts(day, w.s_start[sess], sess + 1)
            sid = (int((self.day0 + timedelta(days=day)).timestamp()) + w.s_start[sess]).astype(
                np.int64
            )
            tables.append(
                self._table(
                    "session_start",
                    start_ts,
                    _params(
                        len(sess),
                        [
                            ("ga_session_id", "int", sid),
                            ("ga_session_number", "int", w.s_number[sess]),
                        ],
                    ),
                    common,
                )
            )
            end_sec = np.minimum(w.s_start[sess] + w.s_duration[sess], 86_399)
            tables.append(
                self._table(
                    "user_engagement",
                    self._ts(day, end_sec, sess + 7),
                    _params(
                        len(sess),
                        [
                            ("ga_session_id", "int", sid),
                            ("engagement_time_msec", "int", w.s_duration[sess] * 1_000),
                        ],
                    ),
                    common,
                )
            )

        # ad_impression
        imps = self._select(self.imps_by, key)
        if len(imps):
            uds = self.imp_ud[imps]
            users = w.ud_user[uds]
            fmt = np.array(w.index.formats, dtype=object)[w.ar_fmt[w.imp_row[imps]]]
            src_names = np.array([cfg.ad_sources[s].name for s in w.index.sources], dtype=object)
            sid = (
                int((self.day0 + timedelta(days=day)).timestamp()) + w.s_start[w.imp_session[imps]]
            ).astype(np.int64)
            tables.append(
                self._table(
                    "ad_impression",
                    self._ts(day, w.imp_sec[imps], imps),
                    _params(
                        len(imps),
                        [
                            ("ad_platform", "string", np.full(len(imps), "AdMob", dtype=object)),
                            ("ad_source", "string", src_names[w.imp_src[imps]]),
                            (
                                "ad_format",
                                "string",
                                np.array([AD_FORMAT_LABEL[f] for f in fmt], dtype=object),
                            ),
                            (
                                "ad_unit_name",
                                "string",
                                np.array(
                                    [self.ad_unit_name[(app.app_id, f)] for f in fmt], dtype=object
                                ),
                            ),
                            ("value", "double", w.imp_micros[imps] / 1e6),
                            ("currency", "string", np.full(len(imps), "USD", dtype=object)),
                            ("ga_session_id", "int", sid),
                        ],
                    ),
                    self._common(users, w.ud_version[uds], day, len(imps)),
                )
            )

        # in_app_purchase
        iap = self._select(self.iap_by, key)
        if len(iap):
            uds = w.iap_ud[iap]
            users = w.ud_user[uds]
            price = w.iap_price_micros[iap] / 1e6
            products = np.array([f"{app.short}_pack_{p}" for p in w.iap_product[iap]], dtype=object)
            tables.append(
                self._table(
                    "in_app_purchase",
                    self._ts(day, w.iap_sec[iap], iap + 3),
                    _params(
                        len(iap),
                        [
                            ("product_id", "string", products),
                            ("price", "double", price),
                            ("value", "double", price),
                            ("currency", "string", np.full(len(iap), "USD", dtype=object)),
                            ("quantity", "int", np.ones(len(iap), dtype=np.int64)),
                        ],
                    ),
                    self._common(users, w.ud_version[uds], day, len(iap)),
                )
            )

        # app_update
        upd = self._select(self.upd_by, key)
        if len(upd):
            uds = self.upd_ud[upd]
            users = w.ud_user[uds]
            first_sess = w.ud_session_offset[uds]
            tables.append(
                self._table(
                    "app_update",
                    self._ts(day, w.s_start[first_sess], uds + 11),
                    _params(
                        len(upd),
                        [("previous_app_version", "string", w.versions[self.upd_prev[upd]])],
                    ),
                    self._common(users, w.ud_version[uds], day, len(upd)),
                )
            )

        if not tables:
            return SCHEMA.empty_table()
        table = pa.concat_tables(tables)
        order = np.lexsort(
            (
                np.asarray(table["event_name"].to_numpy(zero_copy_only=False), dtype=object).astype(
                    str
                ),
                np.asarray(
                    table["user_pseudo_id"].to_numpy(zero_copy_only=False), dtype=object
                ).astype(str),
                table["event_timestamp"].to_numpy(),
            )
        )
        return table.take(pa.array(order))

    def _ud_lookup(self, users: np.ndarray, day: int) -> np.ndarray:
        """User-day row of each user on `day` (users installed that day are always active)."""
        w = self.w
        lo, hi = np.searchsorted(w.ud_day, [day, day + 1])
        day_users = w.ud_user[lo:hi]
        pos = np.searchsorted(day_users, users)
        return lo + pos

    def write(self, out_dir: Path, *, late: dict[tuple[str, int], int]) -> list[dict]:
        """Write every table; return the export log (table, loaded_at) used for freshness."""
        log = []
        for a_idx, app in enumerate(self.w.cfg.apps):
            app_dir = out_dir / app.app_id
            app_dir.mkdir(parents=True, exist_ok=True)
            for day in range(self.n_days):
                table = self.day_table(a_idx, day)
                suffix = (self.day0 + timedelta(days=day)).strftime("%Y%m%d")
                pq.write_table(table, app_dir / f"events_{suffix}.parquet", compression="zstd")
                delay = late.get((app.app_id, day), 0)
                loaded = self.day0 + timedelta(days=day + 1 + delay, hours=4)
                log.append(
                    {
                        "app_id": app.app_id,
                        "table_suffix": suffix,
                        "loaded_at": loaded,
                        "rows": table.num_rows,
                    }
                )
        return log
