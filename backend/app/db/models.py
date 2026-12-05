"""Core tables (SOW section 14). Market-data tables become Timescale hypertables."""
import enum
import uuid
from datetime import datetime

from sqlalchemy import JSON, BigInteger, DateTime, Enum, Float, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


def _uuid() -> str:
    return str(uuid.uuid4())


class Role(str, enum.Enum):
    admin = "admin"
    operator = "operator"
    viewer = "viewer"


# ---------- Users & audit (SOW 15, 14.4) ----------
class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[Role] = mapped_column(Enum(Role), default=Role.viewer)
    is_active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # bumped to revoke every token issued so far (sign out everywhere, password change, deactivation)
    token_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    action: Mapped[str] = mapped_column(String(100))
    detail: Mapped[dict] = mapped_column(JSON, default=dict)


class ConfigVersion(Base):
    """Every strategy-config change, with old/new values (SOW 18, 14.5)."""
    __tablename__ = "config_versions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    config: Mapped[dict] = mapped_column(JSON)
    version: Mapped[str | None] = mapped_column(String(50), nullable=True)
    source: Mapped[str] = mapped_column(String(20), default="yaml", server_default="yaml")  # yaml/admin/rollback
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    diff: Mapped[list | None] = mapped_column(JSON, nullable=True)   # [{"path", "old", "new"}]


class AppSetting(Base):
    """Small operational settings edited from the dashboard (e.g. alert preferences)."""
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(),
                                                 onupdate=func.now())
    updated_by: Mapped[str | None] = mapped_column(String(36), nullable=True)


class Alert(Base):
    """In-app notifications (SOW 11.10); Phase 9 adds delivery channels."""
    __tablename__ = "alerts"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    type: Mapped[str] = mapped_column(String(50), index=True)
    level: Mapped[str] = mapped_column(String(10))           # info / warning / critical
    message: Mapped[str] = mapped_column(String(500))
    detail: Mapped[dict] = mapped_column(JSON, default=dict)


# ---------- Market data (SOW 14.1) ----------
class Candle(Base):
    __tablename__ = "candles"
    symbol: Mapped[str] = mapped_column(String(64), primary_key=True)
    timeframe: Mapped[str] = mapped_column(String(8), primary_key=True)  # 1m,3m,5m,10m,15m
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    open: Mapped[float] = mapped_column(Float)
    high: Mapped[float] = mapped_column(Float)
    low: Mapped[float] = mapped_column(Float)
    close: Mapped[float] = mapped_column(Float)
    volume: Mapped[int] = mapped_column(BigInteger, default=0)
    oi: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    source: Mapped[str] = mapped_column(String(32))


class OptionChainSnapshot(Base):
    __tablename__ = "option_chain"
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    expiry: Mapped[str] = mapped_column(String(10), primary_key=True)
    strike: Mapped[float] = mapped_column(Float, primary_key=True)
    side: Mapped[str] = mapped_column(String(2), primary_key=True)  # CE / PE
    ltp: Mapped[float | None] = mapped_column(Float)
    bid: Mapped[float | None] = mapped_column(Float)
    ask: Mapped[float | None] = mapped_column(Float)
    bid_qty: Mapped[int | None] = mapped_column(BigInteger)
    ask_qty: Mapped[int | None] = mapped_column(BigInteger)
    volume: Mapped[int | None] = mapped_column(BigInteger)
    oi: Mapped[int | None] = mapped_column(BigInteger)
    oi_change: Mapped[int | None] = mapped_column(BigInteger)
    iv: Mapped[float | None] = mapped_column(Float)
    delta: Mapped[float | None] = mapped_column(Float)
    gamma: Mapped[float | None] = mapped_column(Float)
    theta: Mapped[float | None] = mapped_column(Float)
    vega: Mapped[float | None] = mapped_column(Float)
    greeks_source: Mapped[str | None] = mapped_column(String(16), nullable=True)  # local / broker
    source: Mapped[str] = mapped_column(String(32))


class DataQualityEvent(Base):
    """Data-quality issues as they are raised (SOW 4.6, 14.4)."""
    __tablename__ = "data_quality_events"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    kind: Mapped[str] = mapped_column(String(32))
    severity: Mapped[str] = mapped_column(String(10))
    token: Mapped[str | None] = mapped_column(String(32), nullable=True)
    detail: Mapped[str] = mapped_column(String(500))


# ---------- Strategy (SOW 14.2) ----------
class IndicatorSnapshotRow(Base):
    """Indicator values at each completed candle, per instrument and timeframe."""
    __tablename__ = "indicator_snapshots"
    key: Mapped[str] = mapped_column(String(32), primary_key=True)        # nifty / future / vix / stock name
    timeframe: Mapped[str] = mapped_column(String(8), primary_key=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), primary_key=True)
    values: Mapped[dict] = mapped_column(JSON)


class Decision(Base):
    """Decision engine output (SOW 6.5), linked to its analysis run and config (14.5)."""
    __tablename__ = "decisions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    timeframe: Mapped[str] = mapped_column(String(8))
    trigger: Mapped[str] = mapped_column(String(32))
    condition: Mapped[str] = mapped_column(String(16))  # BULLISH/BEARISH/NEUTRAL/NO_TRADE
    direction: Mapped[str | None] = mapped_column(String(4), nullable=True)  # CALL / PUT
    classification: Mapped[str] = mapped_column(String(16))  # A_PLUS/QUALIFIED/WATCH/NO_TRADE
    bullish_score: Mapped[float] = mapped_column(Float)
    bearish_score: Mapped[float] = mapped_column(Float)
    score_difference: Mapped[float] = mapped_column(Float)
    contract_symbol: Mapped[str | None] = mapped_column(String(64), nullable=True)
    contract_score: Mapped[float | None] = mapped_column(Float)
    entry_permitted: Mapped[bool] = mapped_column(default=False, index=True)
    no_trade_reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    detail: Mapped[dict] = mapped_column(JSON)  # full Decision.to_dict()
    analysis_run_id: Mapped[str | None] = mapped_column(ForeignKey("analysis_runs.id"), nullable=True)
    config_version_id: Mapped[int | None] = mapped_column(ForeignKey("config_versions.id"))
    strategy_version: Mapped[str] = mapped_column(String(32))


class AnalysisRun(Base):
    """Every ten-parameter evaluation on a completed candle, with its inputs (SOW 14.5)."""
    __tablename__ = "analysis_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    timeframe: Mapped[str] = mapped_column(String(8))
    trigger: Mapped[str] = mapped_column(String(32))
    readings: Mapped[dict] = mapped_column(JSON)
    selections: Mapped[dict] = mapped_column(JSON)
    flags: Mapped[list] = mapped_column(JSON)
    summary: Mapped[dict] = mapped_column(JSON)
    strategy_version: Mapped[str] = mapped_column(String(32))
    # exact AnalysisInputs used, so the decision can be re-run later (SOW 14.5)
    inputs: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    config_version_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


# ---------- Paper trading (SOW 9, 10, 14.3) ----------
class PaperTrade(Base):
    """One simulated position from entry to final exit (SOW 9.5)."""
    __tablename__ = "paper_trades"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    decision_id: Mapped[str | None] = mapped_column(ForeignKey("decisions.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(12), index=True)          # OPEN / CLOSED
    symbol: Mapped[str] = mapped_column(String(64))
    token: Mapped[str] = mapped_column(String(32))
    side: Mapped[str] = mapped_column(String(2))                          # CE / PE (always bought)
    direction: Mapped[str] = mapped_column(String(4))                     # CALL / PUT
    expiry: Mapped[str] = mapped_column(String(10))
    strike: Mapped[float] = mapped_column(Float)
    lot_size: Mapped[int] = mapped_column(Integer)
    initial_qty: Mapped[int] = mapped_column(Integer)
    qty_open: Mapped[int] = mapped_column(Integer)
    signal_price: Mapped[float | None] = mapped_column(Float, nullable=True)  # ask when the decision fired
    entry_price: Mapped[float] = mapped_column(Float)                    # average fill
    entry_ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    initial_stop: Mapped[float] = mapped_column(Float)
    stop_loss: Mapped[float] = mapped_column(Float)
    target1: Mapped[float] = mapped_column(Float)
    target2: Mapped[float] = mapped_column(Float)
    exit_price: Mapped[float | None] = mapped_column(Float, nullable=True)  # average across exits
    exit_ts: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    exit_reason: Mapped[str | None] = mapped_column(String(32), nullable=True)
    gross_pnl: Mapped[float] = mapped_column(Float, default=0)            # realized, before costs
    charges: Mapped[float] = mapped_column(Float, default=0)
    realized_pnl: Mapped[float] = mapped_column(Float, default=0)         # after costs
    state: Mapped[dict] = mapped_column(JSON)                             # position state machine
    sizing: Mapped[dict] = mapped_column(JSON)
    strategy_version: Mapped[str] = mapped_column(String(32))


class PaperOrder(Base):
    """Simulated order: validation, acceptance, fills, rejection (SOW 9.2)."""
    __tablename__ = "paper_orders"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    trade_id: Mapped[str | None] = mapped_column(ForeignKey("paper_trades.id"), nullable=True, index=True)
    decision_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    symbol: Mapped[str] = mapped_column(String(64))
    side: Mapped[str] = mapped_column(String(4))                          # BUY / SELL
    purpose: Mapped[str] = mapped_column(String(32))                      # entry / stop_loss / target1_partial ...
    requested_qty: Mapped[int] = mapped_column(Integer)
    filled_qty: Mapped[int] = mapped_column(Integer, default=0)
    avg_price: Mapped[float | None] = mapped_column(Float, nullable=True)
    status: Mapped[str] = mapped_column(String(10))                       # FILLED / PARTIAL / REJECTED
    reject_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    slippage: Mapped[float] = mapped_column(Float, default=0)
    costs: Mapped[dict] = mapped_column(JSON, default=dict)
    quote: Mapped[dict] = mapped_column(JSON, default=dict)               # book used for the fill
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)


class TradeEvent(Base):
    """Every lifecycle step of a paper trade (SOW 9.5)."""
    __tablename__ = "trade_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_id: Mapped[str] = mapped_column(ForeignKey("paper_trades.id"), index=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    event: Mapped[str] = mapped_column(String(32))
    detail: Mapped[dict] = mapped_column(JSON, default=dict)


class RiskEvent(Base):
    """Blocked entries, kill switch changes, limit breaches (SOW 10, 20)."""
    __tablename__ = "risk_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    rule: Mapped[str] = mapped_column(String(32))
    action: Mapped[str] = mapped_column(String(32))
    detail: Mapped[str] = mapped_column(String(500))
    decision_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)


HYPERTABLES = {"candles": "ts", "option_chain": "ts", "indicator_snapshots": "ts"}


# ---------- Backtesting (SOW 12) ----------
class BacktestRun(Base):
    __tablename__ = "backtest_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(16), default="queued")   # queued/running/done/failed/cancelled
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    params: Mapped[dict] = mapped_column(JSON)            # date range, timeframes, validation, overrides
    config: Mapped[dict] = mapped_column(JSON)            # full effective strategy config used
    config_version_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    results: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BacktestTrade(Base):
    __tablename__ = "backtest_trades"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("backtest_runs.id", ondelete="CASCADE"), index=True)
    timeframe: Mapped[str] = mapped_column(String(8))
    symbol: Mapped[str] = mapped_column(String(64))
    direction: Mapped[str] = mapped_column(String(4))
    expiry: Mapped[str] = mapped_column(String(10))
    strike: Mapped[float] = mapped_column(Float)
    qty: Mapped[int] = mapped_column(Integer)
    entry_ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    entry_price: Mapped[float] = mapped_column(Float)
    initial_stop: Mapped[float] = mapped_column(Float)
    exit_ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    exit_price: Mapped[float] = mapped_column(Float)
    exit_reason: Mapped[str] = mapped_column(String(32))
    gross_pnl: Mapped[float] = mapped_column(Float)
    charges: Mapped[float] = mapped_column(Float)
    realized_pnl: Mapped[float] = mapped_column(Float)
    classification: Mapped[str | None] = mapped_column(String(16), nullable=True)
    condition: Mapped[str | None] = mapped_column(String(16), nullable=True)
    bullish_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    bearish_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    market_conditions: Mapped[list] = mapped_column(JSON, default=list)
    detail: Mapped[dict] = mapped_column(JSON, default=dict)   # exits, events, contract score


class NotificationDelivery(Base):
    """One attempt to deliver an alert or report to Telegram/email (SOW 20), kept for audit."""
    __tablename__ = "notification_deliveries"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
    alert_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(50))            # alert type, "daily_report" or "test"
    channel: Mapped[str] = mapped_column(String(16))         # telegram / email
    recipient: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(10))          # sent / failed
    attempts: Mapped[int] = mapped_column(Integer, default=1)
    error: Mapped[str | None] = mapped_column(String(500), nullable=True)
