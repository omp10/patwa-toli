"""Angel One SmartAPI REST session: TOTP login, token refresh, throttling.

Endpoint paths and payloads follow the public SmartAPI docs (smartapi.angelbroking.com/docs);
verify against a live account during integration (SOW 13.4).
"""
import asyncio
import logging
import time
from typing import Any

import httpx
import pyotp

log = logging.getLogger(__name__)

BASE_URL = "https://apiconnect.angelone.in"
LOGIN = "/rest/auth/angelbroking/user/v1/loginByPassword"
LOGOUT = "/rest/secure/angelbroking/user/v1/logout"

# Documented per-second limits; a little under to be safe.
RATE_LIMITS = {
    LOGIN: 1.0,
    "/rest/secure/angelbroking/historical/v1/getCandleData": 2.5,
    "/rest/secure/angelbroking/market/v1/quote/": 8.0,
    "/rest/secure/angelbroking/marketData/v1/optionGreek": 1.0,
}
TOKEN_ERRORS = {"AG8001", "AG8002", "AG8003", "AB1010"}  # invalid / expired token


class AngelAPIError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code


class AngelSession:
    def __init__(self, api_key: str, client_code: str, pin: str, totp_secret: str,
                 http: httpx.AsyncClient | None = None):
        self.api_key, self.client_code, self.pin, self.totp_secret = api_key, client_code, pin, totp_secret
        self.http = http or httpx.AsyncClient(base_url=BASE_URL, timeout=15)
        self.jwt: str | None = None
        self.refresh_token: str | None = None
        self.feed_token: str | None = None
        self._last_call: dict[str, float] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._login_lock = asyncio.Lock()

    def _headers(self) -> dict[str, str]:
        h = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-UserType": "USER",
            "X-SourceID": "WEB",
            "X-ClientLocalIP": "127.0.0.1",
            "X-ClientPublicIP": "127.0.0.1",
            "X-MACAddress": "00:00:00:00:00:00",
            "X-PrivateKey": self.api_key,
        }
        if self.jwt:
            h["Authorization"] = f"Bearer {self.jwt}"
        return h

    async def login(self) -> None:
        async with self._login_lock:
            body = {"clientcode": self.client_code, "password": self.pin,
                    "totp": pyotp.TOTP(self.totp_secret).now()}
            self.jwt = None
            data = await self._raw("POST", LOGIN, body)
            self.jwt = data["jwtToken"].removeprefix("Bearer ")
            self.refresh_token = data.get("refreshToken")
            self.feed_token = data["feedToken"]
            log.info("angelone: logged in as %s", self.client_code)

    async def logout(self) -> None:
        if self.jwt:
            try:
                await self._raw("POST", LOGOUT, {"clientcode": self.client_code})
            finally:
                self.jwt = None
        await self.http.aclose()

    async def _throttle(self, path: str) -> None:
        rate = RATE_LIMITS.get(path)
        if not rate:
            return
        lock = self._locks.setdefault(path, asyncio.Lock())
        async with lock:
            wait = self._last_call.get(path, 0) + 1 / rate - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            self._last_call[path] = time.monotonic()

    async def _raw(self, method: str, path: str, body: dict | None = None) -> Any:
        await self._throttle(path)
        r = await self.http.request(method, path, json=body, headers=self._headers())
        if r.status_code == 403 or r.status_code == 401:
            raise AngelAPIError("HTTP401", r.text[:200])
        r.raise_for_status()
        payload = r.json()
        if not payload.get("status", False):
            raise AngelAPIError(payload.get("errorcode") or "UNKNOWN", payload.get("message", ""))
        return payload.get("data")

    async def call(self, method: str, path: str, body: dict | None = None, *, retries: int = 3) -> Any:
        if not self.jwt:
            await self.login()
        for attempt in range(retries):
            try:
                return await self._raw(method, path, body)
            except AngelAPIError as e:
                if e.code in TOKEN_ERRORS or e.code == "HTTP401":
                    log.warning("angelone: token rejected (%s), re-login", e.code)
                    await self.login()
                    continue
                if e.code in {"AB1004", "AB2001"} and attempt < retries - 1:  # transient server errors
                    await asyncio.sleep(1 + attempt)
                    continue
                raise
            except (httpx.TransportError, httpx.HTTPStatusError) as e:
                if attempt == retries - 1:
                    raise
                log.warning("angelone: %s %s failed (%s), retrying", method, path, e)
                await asyncio.sleep(1 + attempt)
        raise AngelAPIError("RETRIES", f"{path} failed after {retries} attempts")
