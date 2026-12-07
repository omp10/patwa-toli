"""timescale compression and retention

Compresses time-series chunks older than 30 days (typically 90%+ smaller, still readable by backtests)
and drops indicator snapshots older than 90 days, which can be rebuilt from candles. Candles and option
chains are kept: they are the backtesting history.

Revision ID: 8c41d2a7f0b3
Revises: 2eeccb1bfeb7
Create Date: 2026-12-07 11:40:00
"""
from collections.abc import Sequence

from alembic import op

revision: str = "8c41d2a7f0b3"
down_revision: str | None = "2eeccb1bfeb7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# table -> segment-by columns (rows that are read together)
TABLES = {"candles": "symbol, timeframe", "option_chain": "expiry", "indicator_snapshots": "key, timeframe"}
COMPRESS_AFTER = "30 days"
RETAIN = {"indicator_snapshots": "90 days"}


def _has_timescale() -> bool:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return False
    return bind.exec_driver_sql("SELECT 1 FROM pg_extension WHERE extname = 'timescaledb'").first() is not None


def upgrade() -> None:
    if not _has_timescale():
        return
    for table, seg in TABLES.items():
        op.execute(f"ALTER TABLE {table} SET (timescaledb.compress, timescaledb.compress_segmentby = '{seg}', "
                   f"timescaledb.compress_orderby = 'ts DESC')")
        op.execute(f"SELECT add_compression_policy('{table}', INTERVAL '{COMPRESS_AFTER}', if_not_exists => TRUE)")
    for table, keep in RETAIN.items():
        op.execute(f"SELECT add_retention_policy('{table}', INTERVAL '{keep}', if_not_exists => TRUE)")


def downgrade() -> None:
    if not _has_timescale():
        return
    for table in RETAIN:
        op.execute(f"SELECT remove_retention_policy('{table}', if_exists => TRUE)")
    for table in TABLES:
        op.execute(f"SELECT remove_compression_policy('{table}', if_exists => TRUE)")
        op.execute(f"SELECT decompress_chunk(c, if_compressed => TRUE) FROM show_chunks('{table}') c")
        op.execute(f"ALTER TABLE {table} SET (timescaledb.compress = false)")
