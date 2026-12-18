import re
from functools import lru_cache
from pathlib import Path

import yaml
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.candles.builder import TIMEFRAMES
from app.strategy.rule_fields import FIELDS as RULE_FIELDS, OPS as RULE_OPS

CONFIG_PATH = Path(__file__).with_name("strategy.yaml")


class Weights(BaseModel):
    open_interest: float
    heavyweights: float
    india_vix: float
    delta: float
    gamma: float
    theta: float
    vega: float
    atm_itm: float
    eps: float

    @model_validator(mode="after")
    def total_100(self):
        total = sum(self.model_dump().values())
        if abs(total - 100) > 1e-6:
            raise ValueError(f"weights must total 100, got {total}")
        return self


class Thresholds(BaseModel):
    a_plus: float
    qualified: float
    watch: float
    min_score_difference: float
    min_contract_score: float

    @model_validator(mode="after")
    def ordered(self):
        if not (self.a_plus > self.qualified > self.watch):
            raise ValueError("thresholds must satisfy a_plus > qualified > watch")
        return self


class Timeframes(BaseModel):
    active: str
    compare: list[str]
    higher: str
    confirm_on_candle_close: bool = True

    @model_validator(mode="after")
    def known(self):
        bad = [t for t in (self.active, self.higher, *self.compare) if t not in TIMEFRAMES]
        if bad:
            raise ValueError(f"unknown timeframes {bad}; choose from {list(TIMEFRAMES)}")
        if TIMEFRAMES[self.higher] < TIMEFRAMES[self.active]:
            raise ValueError("the higher timeframe must not be shorter than the active one")
        return self


class Indicators(BaseModel):
    wma_fast: int = 3
    wma_slow: int = 10
    ema_trend: int = 50
    volume_sma: int = 20
    swing_k: int = 3
    min_body_pct: float = 0.5
    max_opposite_wick_pct: float = 0.3
    high_rel_volume: float = 1.5
    rv_period: int = 30
    atr_period: int = 14
    volume_proxy: str = "future"

    def params(self):
        from app.indicators.engine import IndicatorParams
        return IndicatorParams(**self.model_dump(exclude={"volume_proxy"}))


class GreeksConfig(BaseModel):
    source: str = "local"
    risk_free_rate: float = 0.065
    max_spread_pct_for_mid: float = 5.0
    iv_policy: str = "otm"
    parity_strikes: int = 3
    disagreement_warn_iv_pts: float = 2.0

    def params(self):
        from app.greeks.chain import GreeksParams
        return GreeksParams(self.risk_free_rate, self.max_spread_pct_for_mid, self.iv_policy, self.parity_strikes)


class Contract(BaseModel):
    delta_ranges: dict[str, tuple[float, float]]
    max_spread_pct: float
    min_volume: int
    min_oi: int
    prefer: str
    itm_depth: int = 3
    itm_preference_margin: float = 5
    min_depth_lots: float = 5
    min_premium: float = 20
    max_premium: float = 600
    holding_minutes: float = 30
    gamma_share: tuple[float, float] = (0.02, 0.25)
    theta_to_move: tuple[float, float] = (0.25, 0.75)
    iv_rv: tuple[float, float] = (1.2, 1.8)
    iv_trend_minutes: int = 30
    iv_drop_pts: float = 1.5
    allow_expiry_day: bool = True
    expiry_day_cutoff: str = "13:30"


class OIConfig(BaseModel):
    interval_minutes: int = 15
    atm_band_strikes: int = 5
    min_oi_change_pct: float = 0.5
    weights: dict[str, float] = {"futures": 0.35, "option_flow": 0.40, "pcr_change": 0.15, "level_shift": 0.10}


class HeavyweightsConfig(BaseModel):
    contribution_scale_pct: float = 0.25
    max_single_share: float = 0.5
    weights: dict[str, float] = {"contribution": 0.35, "vwap": 0.25, "momentum": 0.20, "volume": 0.20}


class VixConfig(BaseModel):
    min: float = 10
    max: float = 28
    abnormal: float = 35
    spike_pct: float = 8
    spike_window_minutes: int = 15
    fall_pct: float = 6


class EPSConfig(BaseModel):
    weights: dict[str, float] = {"wma_cross": 0.20, "ema": 0.15, "vwap": 0.15, "volume": 0.10, "candle": 0.10,
                                 "trigger": 0.10, "higher_tf": 0.10, "structure": 0.10}


class Analysis(BaseModel):
    oi: OIConfig = OIConfig()
    heavyweights: HeavyweightsConfig = HeavyweightsConfig()
    vix: VixConfig = VixConfig()
    eps: EPSConfig = EPSConfig()


class Risk(BaseModel):
    capital: float
    risk_per_trade_pct: float
    daily_loss_limit_pct: float
    max_positions: int
    consecutive_loss_cooldown: int
    averaging_down: bool
    allow_duplicate_entry: bool
    kill_switch: bool
    stop_loss_pct: float                                   # used by stop_mode premium_pct, and as the fallback
    target_rr: list[float]                                 # T1, T2 as multiples of the initial risk
    stop_mode: Literal["premium_pct", "atr"] = "premium_pct"
    atr_multiplier: float = Field(1.5, ge=1, le=5)          # stop = |delta| x NIFTY ATR x this
    target_mode: Literal["rr", "points"] = "rr"
    target_points: list[float] = [50, 100]                 # NIFTY points for T1, T2 when target_mode is points
    max_rr: float | None = 2.0                             # no target further than this many R (None = no cap)
    trailing_activation_rr: float
    trail_distance_r: float = 1.0
    t1_exit_pct: float = 50
    breakeven_after_t1: bool = True
    cooldown_minutes: int = 60
    max_lots: int = 10
    max_capital_use_pct: float = 40
    entry_window: tuple[str, str] = ("09:20", "15:00")
    square_off_time: str = "15:15"
    max_holding_minutes: int = 90
    max_decision_age_s: int = Field(30, ge=1)              # older queued decisions may still exit, never enter
    exit_on_opposite_signal: bool = True
    exit_on_flags: list[str] = ["vix_abnormal"]
    kill_switch_positions: str = "close_all"

    @model_validator(mode="after")
    def exits(self):
        for name in ("target_rr", "target_points"):
            v = getattr(self, name)
            if len(v) != 2 or not (0 < v[0] <= v[1]):
                raise ValueError(f"{name} needs two positive values, T1 <= T2")
        if self.max_rr is not None and self.max_rr <= 0:
            raise ValueError("max_rr must be positive (or null for no cap)")
        return self


class Charges(BaseModel):
    stt_sell_pct: float = 0.1
    exchange_txn_pct: float = 0.03503
    sebi_fee_pct: float = 0.0001
    stamp_duty_buy_pct: float = 0.003
    gst_pct: float = 18


class Execution(BaseModel):
    slippage_ticks: int
    latency_ms: int
    brokerage_per_order: float
    allow_partial_fills: bool = True
    freeze_qty: int = 1800
    charges: Charges = Charges()


class DecisionConfig(BaseModel):
    enabled: dict[str, bool] = {}
    required: list[str] = ["eps", "atm_itm"]
    directional: list[str] = ["open_interest", "heavyweights", "eps"]
    support_min: float = 0.5
    conflict_min_opposite: float = 0.5
    conflict_factor: float = 0.5
    entry_classes: list[str] = ["A_PLUS", "QUALIFIED"]


class MarketConditionRules(BaseModel):
    """How a session is tagged for 'results by market condition' (SOW 12.3). Percentages of NIFTY."""
    trend_move_pct: float = 0.6        # |close - open| >= this and close in the outer third of the range
    sideways_range_pct: float = 0.6    # high - low below this
    high_vix: float = 18.0             # VIX at the open
    low_vix: float = 12.0
    gap_pct: float = 0.4               # open vs previous close
    reversal_pct: float = 0.5          # moved this far one way from the open, then closed beyond the open
    abnormal_range_pct: float = 2.5    # intraday range
    abnormal_vix_change_pct: float = 15.0


class BacktestConfig(BaseModel):
    warmup_days: int = 5               # sessions replayed before the start date to warm indicators up
    timeframes: list[str] = ["3m", "5m", "10m"]   # compared side by side (SOW 7)
    lot_size: int = 75                 # used when history has no instrument master; VERIFY per period
    max_chain_age_s: int = 180         # older option-chain data blocks entries (data-quality rule)
    conditions: MarketConditionRules = MarketConditionRules()

    @model_validator(mode="after")
    def known(self):
        if bad := [t for t in self.timeframes if t not in TIMEFRAMES]:
            raise ValueError(f"unknown backtest timeframes {bad}")
        return self


RuleAction = Literal["BUY_CALL", "BUY_PUT", "BLOCK"]


class RuleCondition(BaseModel):
    """`field` compared with a fixed `value`, or with `other` (another number field)."""
    model_config = ConfigDict(extra="forbid")
    field: str
    op: Literal[">", ">=", "<", "<=", "==", "!="]
    value: bool | float | str | None = None
    other: str | None = None

    @model_validator(mode="after")
    def check(self):
        f = RULE_FIELDS.get(self.field)
        if f is None:
            raise ValueError(f"unknown field '{self.field}'")
        if self.op not in RULE_OPS[f.kind]:
            raise ValueError(f"'{self.op}' cannot be used with {f.label} (use {', '.join(RULE_OPS[f.kind])})")
        if (self.value is None) == (self.other is None):
            raise ValueError(f"{f.label}: give a value, or another field to compare with (not both)")
        if self.other is not None:
            o = RULE_FIELDS.get(self.other)
            if o is None:
                raise ValueError(f"unknown field '{self.other}'")
            if f.kind != "number" or o.kind != "number":
                raise ValueError(f"only numbers can be compared with another field ({f.label} vs {o.label})")
            return self
        v = self.value
        if f.kind == "number" and (isinstance(v, bool) or not isinstance(v, (int, float))):
            raise ValueError(f"{f.label} needs a number, got {v!r}")
        if f.kind == "yesno" and not isinstance(v, bool):
            raise ValueError(f"{f.label} needs true or false, got {v!r}")
        if f.kind == "choice" and v not in {o for o, _ in f.options}:
            raise ValueError(f"{f.label} must be one of {', '.join(o for o, _ in f.options)}, got {v!r}")
        if f.kind == "time":
            if isinstance(v, (int, float)) and not isinstance(v, bool):   # YAML reads an unquoted 10:30 as 630
                v = self.value = f"{int(v) // 60:02d}:{int(v) % 60:02d}"
            if not isinstance(v, str) or not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v):
                raise ValueError(f"{f.label} needs a time as HH:MM, got {v!r}")
        return self


class Rule(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)
    enabled: bool = True
    action: RuleAction
    match: Literal["all", "any"] = "all"            # all conditions, or at least one
    conditions: list[RuleCondition] = Field(min_length=1, max_length=20)


class RulesConfig(BaseModel):
    """off: the score decides (rules ignored). confirm: the score decides and a matching BUY rule for the same
    direction must agree (when any BUY rule exists). only: BUY rules decide the direction; scores are shown
    for information. In every mode a matching BLOCK rule stops new entries, and the safety checks (data
    quality, VIX, contract liquidity, candle close, risk limits) still apply."""
    model_config = ConfigDict(extra="forbid")
    mode: Literal["off", "confirm", "only"] = "off"
    rules: list[Rule] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def check(self):
        names = [r.name.strip().lower() for r in self.rules]
        if dup := sorted({n for n in names if names.count(n) > 1}):
            raise ValueError(f"rule names must be unique: {', '.join(dup)}")
        if self.mode == "only" and not any(r.enabled and r.action != "BLOCK" for r in self.rules):
            raise ValueError("'rules only' needs at least one enabled BUY CALL or BUY PUT rule")
        return self


class StrategyConfig(BaseModel):
    version: str
    weights: Weights
    thresholds: Thresholds
    timeframes: Timeframes
    indicators: Indicators = Indicators()
    greeks: GreeksConfig = GreeksConfig()
    analysis: Analysis = Analysis()
    decision: DecisionConfig = DecisionConfig()
    contract: Contract
    risk: Risk
    execution: Execution
    backtest: BacktestConfig = BacktestConfig()
    rules: RulesConfig = RulesConfig()


@lru_cache
def load_strategy_config(path: Path = CONFIG_PATH) -> StrategyConfig:
    return StrategyConfig.model_validate(yaml.safe_load(path.read_text()))
