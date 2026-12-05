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
