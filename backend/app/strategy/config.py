from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, model_validator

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
    stop_loss_pct: float
    target_rr: list[float]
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
    exit_on_opposite_signal: bool = True
    exit_on_flags: list[str] = ["vix_abnormal"]
    kill_switch_positions: str = "close_all"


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


@lru_cache
def load_strategy_config(path: Path = CONFIG_PATH) -> StrategyConfig:
    return StrategyConfig.model_validate(yaml.safe_load(path.read_text()))
