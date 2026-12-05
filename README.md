# PATWA TOLI A+ ULTRA

NIFTY options **paper-trading** platform (BUY CE / BUY PE only). Live order placement is hard-disabled.

## Run
```
cp .env.example .env     # set JWT_SECRET and the bootstrap admin password
docker compose up -d --build
docker compose exec backend pytest -q
```
- API docs: http://localhost:8000/docs
- Dashboard: http://localhost:3000

## Layout
- `backend/app/core` - settings, auth/JWT
- `backend/app/db` - SQLAlchemy models (Timescale hypertables for candles/option chain)
- `backend/app/api` - FastAPI routes (auth, health, strategy config)
- `backend/app/brokers/base.py` - broker-independent data interface (adapters per broker)
- `backend/app/strategy/strategy.yaml` - weights, thresholds, risk limits (SOW 6/10/18)
- `frontend/` - Vite + React dashboard

## Roadmap
0 Skeleton (done) · 1 Angel One market data · 2 Candles & indicators · 3 Greeks · 4 Ten parameters ·
5 Decision engine · 6 Risk & paper execution · 7 Dashboard · 8 Backtesting · 9 Reports & alerts

## Real-data validation (Angel One)
1. Put the Angel One SmartAPI values in `.env` (`ANGEL_API_KEY`, `ANGEL_CLIENT_CODE`, `ANGEL_PIN`,
   `ANGEL_TOTP_SECRET`) and set `BROKER=angelone`, then `docker compose up -d`.
2. Check the connection (any time; the stream part only runs 09:15-15:30 IST on trading days):
   `docker compose exec backend python -m app.validation.broker_check --stream-seconds 120`
   The result is graded PASS/WARN/FAIL per item and appears in the System Health report.
3. Rebuild real option history for backtests:
   `docker compose exec backend python -m app.validation.option_history --days 10 --strikes 10`
   Only contracts still listed have history, so sessions whose weekly expiry has passed are skipped.
   Rows are tagged `angelone_history`; backtests using them say that bid/ask is modeled and OI/depth unknown.
   The market-data worker also records full chains live every 30 s, which is the most faithful data.
4. Paper-trade for a few weeks and watch the **Signal Follow-through** report (Reports tab): how often NIFTY
   moved the signalled way after 5/15/30 minutes, by setup, plus entry slippage and rejected orders.
