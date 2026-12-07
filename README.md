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
- `backend/app/brokers` - broker-independent data interface; Angel One and mock adapters
- `backend/app/marketdata`, `candles`, `indicators`, `greeks` - live feed, validation, candles, indicators, Greeks
- `backend/app/analysis`, `decision` - the ten parameters, scoring, contract selection, decision replay
- `backend/app/trading` - risk rules and paper execution (never sends broker orders)
- `backend/app/backtest` - minute-by-minute replay through the same engines
- `backend/app/reports`, `alerts`, `notify` - reports and exports, alerts, Telegram/email delivery
- `backend/app/validation` - broker check and option-history rebuild
- `backend/app/workers` - one process per service (see `docker-compose.yml`)
- `backend/app/strategy/strategy.yaml` - seed strategy config (live config is versioned in the database)
- `frontend/` - Vite + React dashboard

## Roadmap
0 Skeleton (done) · 1 Angel One market data · 2 Candles & indicators · 3 Greeks · 4 Ten parameters ·
5 Decision engine · 6 Risk & paper execution · 7 Dashboard · 8 Backtesting · 9 Reports & alerts (all done)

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

## Production deployment
`docker-compose.prod.yml` is a separate, self-contained stack: code baked into images, only HTTPS
exposed (Caddy, ports 80/443), Redis persisted, logs rotated, nightly backups.

1. On the server, copy the repository and create `.env` from `.env.example`. Set at least:
   `APP_ENV` is forced to `paper` here, and the backend **refuses to start** unless `JWT_SECRET` is a
   random 32+ character string, `POSTGRES_PASSWORD` is not the development default, and
   `BOOTSTRAP_ADMIN_PASSWORD` is 12+ characters. Set `DOMAIN` to your hostname (its DNS must point at
   the server, ports 80 and 443 open) and Caddy fetches a Let's Encrypt certificate itself.
2. `docker compose -f docker-compose.prod.yml up -d --build`
3. Sign in at `https://<DOMAIN>`, change the admin password, then clear `BOOTSTRAP_ADMIN_PASSWORD`.

**Backups.** The `backup` service writes `./backups/patwa-<date>.dump` daily at `BACKUP_AT` (IST) and
keeps `BACKUP_KEEP_DAYS`. Copy that folder off the server (another machine or cloud storage): a backup on
the same disk does not survive the disk. Take one now:
`docker compose -f docker-compose.prod.yml run --rm -e BACKUP_NOW=1 backup`.
Restore (replaces all data; stop the app services first, as the script header shows):
`docker compose -f docker-compose.prod.yml run --rm --entrypoint sh backup /infra/restore.sh /backups/<file>.dump`

**Data growth.** Candles, option chains and indicator snapshots are compressed after 30 days (still
readable by backtests). Indicator snapshots older than 90 days are dropped; they can be rebuilt from candles.

**Uptime monitoring.** Point an external monitor (e.g. UptimeRobot, Healthchecks.io, Better Stack) at
`https://<DOMAIN>/api/health/ready`. It returns 200 only when the database, Redis, market data and the
trader are alive, and 503 naming what failed. This catches what the built-in watchdog cannot: the whole
server or Docker being down.
