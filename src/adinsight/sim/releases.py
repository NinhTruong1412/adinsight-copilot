"""Release calendar per app: a release every N days, plus hotfixes after broken SDK upgrades."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np

from adinsight.sim.config import AnomalyCatalog, AppCfg, SimulationConfig


@dataclass(frozen=True)
class Release:
    app_id: str
    version: str
    day: int  # days since start_date; negative for the version live before the window
    sdk: str
    is_hotfix: bool


def _bump_minor(version: str, k: int) -> str:
    major, minor, _patch = (int(x) for x in version.split("."))
    return f"{major}.{minor + k}.0"


def _bump_patch(version: str) -> str:
    major, minor, patch = (int(x) for x in version.split("."))
    return f"{major}.{minor}.{patch + 1}"


def app_releases(cfg: SimulationConfig, app: AppCfg, catalog: AnomalyCatalog) -> list[Release]:
    """Regular releases (SDK bumped every third one) and a hotfix after each `sdk_broken`.

    A hotfix patches the SDK (24.5.0 -> 24.5.1); later releases keep the patched SDK until the
    next planned upgrade, so the SDK never goes backwards.
    """
    releases = [Release(app.app_id, app.first_version, -10, app.sdk_versions[0], False)]
    k = 1
    while (day := app.release_offset_days + cfg.release_every_days * (k - 1)) < cfg.days:
        sdk = app.sdk_versions[min(k // 3, len(app.sdk_versions) - 1)]
        releases.append(Release(app.app_id, _bump_minor(app.first_version, k), day, sdk, False))
        k += 1
    hotfixes = []
    for anomaly in catalog.anomalies:
        if anomaly.type != "sdk_broken" or anomaly.app != app.app_id:
            continue
        if (anomaly.start - cfg.start_date).days >= cfg.days:
            continue  # outside a shortened window (tests)
        broken = next((r for r in releases if r.version == anomaly.scope.version), None)
        if broken is None:
            raise ValueError(f"{anomaly.id}: no release {anomaly.scope.version} for {app.app_id}")
        if broken.day != (anomaly.start - cfg.start_date).days:
            raise ValueError(f"{anomaly.id}: start must be the release day of {broken.version}")
        hotfix_day = (anomaly.end - cfg.start_date).days + 1
        if hotfix_day < cfg.days:
            hotfixes.append(
                Release(
                    app.app_id,
                    _bump_patch(broken.version),
                    hotfix_day,
                    _bump_patch(broken.sdk),
                    True,
                )
            )
    patched: dict[str, str] = {}
    out = []
    for r in sorted(releases + hotfixes, key=lambda r: r.day):
        if r.is_hotfix:
            patched[r.sdk.rsplit(".", 1)[0]] = r.sdk  # keyed by major.minor
        elif (key := r.sdk.rsplit(".", 1)[0]) in patched:
            r = Release(r.app_id, r.version, r.day, patched[key], r.is_hotfix)
        out.append(r)
    return out


def adoption(days_since_release: np.ndarray, adoption_days: int) -> np.ndarray:
    """Share of active users already on a release: logistic, ~1% on day 0, ~99% after N days."""
    mid, width = adoption_days / 2, adoption_days / 9
    return 1.0 / (1.0 + np.exp(-(days_since_release - mid) / width))


def release_date(cfg: SimulationConfig, release: Release) -> date:
    return cfg.start_date + timedelta(days=release.day)
