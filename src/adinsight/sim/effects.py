"""How each labelled anomaly changes the simulation parameters, computed over whole arrays.

Every function returns a multiplier (or mask) aligned with its input arrays, so the generator
applies anomalies before aggregating and their traces agree across every table.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from adinsight.sim.config import Anomaly, AnomalyCatalog, SimulationConfig


@dataclass(frozen=True)
class Index:
    """Integer codes used by the array-based generator."""

    apps: list[str]
    countries: list[str]
    formats: list[str]
    sources: list[str]

    @classmethod
    def from_config(cls, cfg: SimulationConfig) -> Index:
        return cls(
            [a.app_id for a in cfg.apps],
            list(cfg.countries),
            list(cfg.formats),
            list(cfg.ad_sources),
        )


class Effects:
    def __init__(self, cfg: SimulationConfig, catalog: AnomalyCatalog, index: Index) -> None:
        self.cfg, self.index = cfg, index
        self.anomalies = catalog.anomalies

    # --- helpers -----------------------------------------------------------------------
    def _of(self, *types: str) -> list[Anomaly]:
        return [a for a in self.anomalies if a.type in types]

    def _days(self, a: Anomaly) -> tuple[int, int]:
        return (a.start - self.cfg.start_date).days, (a.end - self.cfg.start_date).days

    def _mask(
        self,
        a: Anomaly,
        app: np.ndarray,
        day: np.ndarray,
        country: np.ndarray | None = None,
        fmt: np.ndarray | None = None,
    ) -> np.ndarray:
        lo, hi = self._days(a)
        m = (day >= lo) & (day <= hi)
        if a.app is not None:
            m &= app == self.index.apps.index(a.app)
        if country is not None and a.scope.countries:
            codes = [self.index.countries.index(c) for c in a.scope.countries]
            m &= np.isin(country, codes)
        if fmt is not None and a.scope.format:
            m &= fmt == self.index.formats.index(a.scope.format)
        return m

    # --- acquisition ---------------------------------------------------------------------
    def extra_installs(self, app_idx: int, campaign_id: str) -> list[tuple[Anomaly, int, int]]:
        """Traffic shifts that add installs to this campaign: (anomaly, first, last day)."""
        out = []
        for a in self._of("traffic_shift_low_tier"):
            if a.app == self.index.apps[app_idx] and a.scope.campaign == campaign_id:
                out.append((a, *self._days(a)))
        return out

    def cpi_multiplier(self, campaign: np.ndarray, day: np.ndarray) -> np.ndarray:
        mult = np.ones(len(day))
        for a in self._of("cpi_increase"):
            lo, hi = self._days(a)
            m = (campaign == a.scope.campaign) & (day >= lo) & (day <= hi)
            mult[m] *= a.params["cpi_multiplier"]
        return mult

    # --- engagement ----------------------------------------------------------------------
    def retention_multiplier(self, app: np.ndarray, day: np.ndarray) -> np.ndarray:
        mult = np.ones(len(day))
        for a in self._of("interstitial_frequency"):
            mult[self._mask(a, app, day)] *= a.params["retention_multiplier"]
        return mult

    def requests_multiplier(self, app: np.ndarray, day: np.ndarray, fmt: np.ndarray) -> np.ndarray:
        mult = np.ones(len(day))
        for a in self._of("interstitial_frequency"):
            mult[self._mask(a, app, day, fmt=fmt)] *= a.params["requests_multiplier"]
        return mult

    # --- ad serving ----------------------------------------------------------------------
    def restricted_share(self, app: np.ndarray, day: np.ndarray) -> np.ndarray:
        share = np.zeros(len(day))
        for a in self._of("serving_restriction"):
            share[self._mask(a, app, day)] = a.params["restricted_share"]
        return share

    def restricted_params(self, app: np.ndarray, day: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Fill and eCPM multipliers for requests served under a restriction."""
        fill, ecpm = np.ones(len(day)), np.ones(len(day))
        for a in self._of("serving_restriction"):
            m = self._mask(a, app, day)
            fill[m] *= a.params["fill_multiplier"]
            ecpm[m] *= a.params["ecpm_multiplier"]
        return fill, ecpm

    def fill_multiplier(
        self, app: np.ndarray, day: np.ndarray, country: np.ndarray, fmt: np.ndarray
    ) -> np.ndarray:
        mult = np.ones(len(day))
        for a in self._of("floor_too_high"):
            mult[self._mask(a, app, day, country, fmt)] *= a.params["fill_multiplier"]
        return mult

    def removed_sources(
        self, app: np.ndarray, day: np.ndarray, country: np.ndarray, fmt: np.ndarray
    ) -> np.ndarray:
        """(rows, sources) True where an ad source lost bidding."""
        removed = np.zeros((len(day), len(self.index.sources)), dtype=bool)
        for a in self._of("ad_source_lost_bidding"):
            m = self._mask(a, app, day, country, fmt)
            removed[m, self.index.sources.index(a.scope.ad_source)] = True
        return removed

    def ecpm_multiplier(
        self, app: np.ndarray, day: np.ndarray, country: np.ndarray, fmt: np.ndarray
    ) -> np.ndarray:
        mult = np.ones(len(day))
        for a in self._of("floor_too_high", "ad_source_lost_bidding", "seasonality"):
            mult[self._mask(a, app, day, country, fmt)] *= a.params["ecpm_multiplier"]
        return mult

    def show_multiplier(self, app: np.ndarray, version: np.ndarray) -> np.ndarray:
        """Broken SDK: lower show rate on that version for as long as users stay on it."""
        mult = np.ones(len(app))
        for a in self._of("sdk_broken"):
            m = (app == self.index.apps.index(a.app)) & (version == a.scope.version)
            mult[m] *= a.params["show_rate_multiplier"]
        return mult

    def crash_free_rate(self, app_id: str, version: str) -> float | None:
        for a in self._of("sdk_broken"):
            if a.app == app_id and a.scope.version == version:
                return a.params["crash_free_rate"]
        return None

    # --- data delivery -------------------------------------------------------------------
    def delay_days(self, source: str, app_id: str, day: int) -> int:
        for a in self._of("data_late"):
            lo, hi = self._days(a)
            if a.scope.source == source and a.app == app_id and lo <= day <= hi:
                return int(a.params["delay_days"])
        return 0

    def active(self, types: tuple[str, ...], app_id: str, day: int) -> list[Anomaly]:
        out = []
        for a in self._of(*types):
            lo, hi = self._days(a)
            if (a.app in (None, app_id)) and lo <= day <= hi:
                out.append(a)
        return out
