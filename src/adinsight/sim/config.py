"""Typed view of configs/simulation.yaml and configs/anomalies.yaml."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, model_validator

SIMULATION_CONFIG = Path("configs/simulation.yaml")
ANOMALIES_CONFIG = Path("configs/anomalies.yaml")

Tier = Literal["T1", "T2", "T3"]


class AppCfg(BaseModel):
    app_id: str
    name: str
    genre: str
    bundle_id: str
    admob_app_id: str
    aliases: list[str]
    platforms: dict[str, float]
    installs_per_day: float = Field(gt=0)
    retention_d1: float = Field(gt=0, lt=1)
    retention_decay: float = Field(gt=0)  # see SimulationConfig.retention_tail_days
    sessions_mean: float = Field(ge=1)
    formats: dict[str, float]
    ecpm_factor: float = Field(gt=0)
    iap_rate: float = Field(ge=0)
    first_version: str
    release_offset_days: int = Field(ge=0)
    sdk_versions: list[str]
    paid_channels: list[str]

    @property
    def short(self) -> str:
        return self.app_id.removeprefix("app_")


class TierCfg(BaseModel):
    install_share: float
    cpi: float


class CountryCfg(BaseModel):
    tier: Tier
    name: str
    weight: float
    ecpm_factor: float


class FormatCfg(BaseModel):
    code: str
    short: str
    fill: dict[Tier, float]
    show_rate: float
    ctr: float
    ecpm: dict[Tier, float]


class AdSourceCfg(BaseModel):
    name: str
    ecpm_factor: float
    share: dict[str, float]


class MonthEdgeCfg(BaseModel):
    start_days: int
    start_factor: float
    end_days: int
    end_factor: float


class ChannelCfg(BaseModel):
    share: float
    cpi_factor: float
    media_source: str


class CampaignCfg(BaseModel):
    tiers: list[Tier]
    weight: float


class SnapshotCfg(BaseModel):
    lag_days: int
    bias: float
    sd: float


class SimulationConfig(BaseModel):
    seed: int
    start_date: date
    days: int = Field(gt=0)
    # Days simulated before start_date so the apps already have users when the data begins.
    # Nothing from those days is written; users installed then show up as returning users.
    warmup_days: int = Field(default=0, ge=0)
    scale: float = Field(gt=0)
    apps: list[AppCfg]
    retention_tail_days: float = Field(gt=0)
    release_every_days: int
    release_adoption_days: int
    tiers: dict[Tier, TierCfg]
    countries: dict[str, CountryCfg]
    formats: dict[str, FormatCfg]
    ecpm_sigma: float
    ad_sources: dict[str, AdSourceCfg]
    weekday_ecpm: list[float] = Field(min_length=7, max_length=7)
    month_edge: MonthEdgeCfg
    weekday_installs: list[float] = Field(min_length=7, max_length=7)
    channels: dict[str, ChannelCfg]
    campaigns: dict[str, CampaignCfg]
    cpi_sigma: float
    iap_prices: list[float]
    iap_price_weights: list[float]
    admob_vs_firebase_sd: float
    snapshots: list[SnapshotCfg]
    crash_free_rate: float
    reviews_per_dau: float

    @model_validator(mode="after")
    def _consistent(self) -> SimulationConfig:
        for app in self.apps:
            unknown = set(app.formats) - set(self.formats)
            if unknown:
                raise ValueError(f"{app.app_id}: unknown formats {sorted(unknown)}")
            bad = set(app.paid_channels) - set(self.channels)
            if bad:
                raise ValueError(f"{app.app_id}: unknown channels {sorted(bad)}")
        return self

    @property
    def end_date(self) -> date:
        """Last simulated day (inclusive)."""
        return self.start_date + timedelta(days=self.days - 1)

    def app(self, app_id: str) -> AppCfg:
        for app in self.apps:
            if app.app_id == app_id:
                return app
        raise KeyError(app_id)

    def campaign_id(self, app_id: str, channel: str, suffix: str) -> str:
        return f"{self.app(app_id).short}_{channel.split('_')[0]}_{suffix}"


AnomalyType = Literal[
    "sdk_broken",
    "ad_source_lost_bidding",
    "traffic_shift_low_tier",
    "floor_too_high",
    "serving_restriction",
    "interstitial_frequency",
    "cpi_increase",
    "seasonality",
    "data_late",
]
CONTROL_TYPES: frozenset[str] = frozenset({"seasonality", "data_late"})


class AnomalyScope(BaseModel):
    countries: list[str] | None = None
    format: str | None = None
    ad_source: str | None = None
    campaign: str | None = None
    version: str | None = None
    source: str | None = None  # data_late: which raw source arrives late


class Anomaly(BaseModel):
    id: str
    type: AnomalyType
    app: str | None  # None: every app (seasonality)
    scope: AnomalyScope = AnomalyScope()
    start: date
    end: date
    params: dict[str, float] = {}
    expected_cause: str
    evidence_docs: list[str] = []
    detectable_metrics: list[str] = []
    split: Literal["dev", "test"]
    overlaps_with: str | None = None
    # Where the detectable metrics are measured, when that differs from where the cause sits
    # (a T3 install surge in one campaign shows up as a lower eCPM for the whole app).
    detect_scope: AnomalyScope | None = None

    @property
    def is_control(self) -> bool:
        return self.type in CONTROL_TYPES

    @model_validator(mode="after")
    def _valid(self) -> Anomaly:
        if self.end < self.start:
            raise ValueError(f"{self.id}: end before start")
        if not self.is_control and not self.detectable_metrics:
            raise ValueError(f"{self.id}: business anomalies need detectable_metrics")
        return self


class AnomalyCatalog(BaseModel):
    anomalies: list[Anomaly]

    @model_validator(mode="after")
    def _unique(self) -> AnomalyCatalog:
        ids = [a.id for a in self.anomalies]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate anomaly ids")
        return self


def load_simulation(
    path: Path = SIMULATION_CONFIG,
    *,
    seed: int | None = None,
    start_date: date | None = None,
    days: int | None = None,
    scale: float | None = None,
) -> SimulationConfig:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    overrides = {"seed": seed, "start_date": start_date, "days": days, "scale": scale}
    raw.update({k: v for k, v in overrides.items() if v is not None})
    return SimulationConfig.model_validate(raw)


def load_anomalies(path: Path = ANOMALIES_CONFIG) -> AnomalyCatalog:
    return AnomalyCatalog.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
