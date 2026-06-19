import json
import threading
import time
import datetime

import requests

from config import BASE_SSE, CG_PLATFORM, DEXTOOLS_API_KEY
from store import DataStore

_MAX_BACKOFF = 60.0
_SSE_STALL   = 45.0   # seconds with no event before reconnect


class RateLimitError(Exception):
    def __init__(self, retry_after: float = 30.0):
        self.retry_after = float(retry_after)
        super().__init__(f"429 rate limited, retry after {retry_after}s")


def _unwrap(sym: str) -> str:
    s = sym.upper()
    if s.startswith("W") and s in {"WETH", "WBTC", "WSOL", "WMATIC", "WAVAX", "WBNB", "WFTM"}:
        return s[1:]
    return s


def _binance_pair(sym: str):
    s     = _unwrap(sym)
    known = {"ETH","BTC","SOL","BNB","MATIC","AVAX","FTM","ARB","OP","LINK","UNI","AAVE","DOGE","XRP","DOT","ADA"}
    return f"{s}USDT" if s in known else None


def resolve_pools(chain: str, address: str):
    ds_url   = dp_url = None
    base_sym = "Token"
    decimals = 9 if chain.lower() == "solana" else 18

    try:
        r = requests.get(f"https://api.dexscreener.com/latest/dex/tokens/{address}", timeout=10)
        if r.ok:
            pairs = r.json().get("pairs") or []
            cp = [p for p in pairs
                  if p.get("chainId", "").lower() == chain.lower()
                  and p.get("baseToken", {}).get("address", "").lower() == address.lower()]
            if not cp:
                cp = [p for p in pairs if p.get("chainId", "").lower() == chain.lower()]
            if cp:
                best     = max(cp, key=lambda p: float(p.get("liquidity", {}).get("usd") or 0))
                pool     = best["pairAddress"]
                base_sym = best.get("baseToken", {}).get("symbol", "Token")
                ds_url   = f"https://api.dexscreener.com/latest/dex/pairs/{chain}/{pool}"
                dp_url   = f"https://api.dexpaprika.com/networks/{chain}/pools/{pool}"
    except Exception:
        pass

    FALLBACK = {
        "ethereum": ("0x88e6a0c2ddd26feeb64f039a2c41296fcb3f5640", "WETH"),
        "solana":   ("Czfq3xZZDmsdGdUyrNLtRhGc47cXcZtLG4crryfu44zE", "SOL"),
    }
    if not ds_url:
        a, s = FALLBACK.get(chain.lower(), ("", "Token"))
        if a:
            ds_url   = f"https://api.dexscreener.com/latest/dex/pairs/{chain}/{a}"
            dp_url   = f"https://api.dexpaprika.com/networks/{chain}/pools/{a}"
            base_sym = s

    if dp_url:
        try:
            r = requests.get(dp_url, timeout=10)
            if r.ok:
                for t in r.json().get("tokens", []):
                    if t.get("id", "").lower() == address.lower():
                        decimals = int(t.get("decimals") or decimals)
                        break
        except Exception:
            pass

    return ds_url, dp_url, base_sym, decimals


def _check_response(r) -> None:
    if r.status_code == 429:
        raise RateLimitError(float(r.headers.get("Retry-After", 30)))
    if r.status_code == 503:
        raise RateLimitError(10)  # treat as backpressure
    r.raise_for_status()


class FeedSession:
    def __init__(self, store: DataStore, chain, address, active, ds_url, dp_url, base_sym, decimals):
        self.stop  = threading.Event()
        self.store = store
        self._launch(chain, address, active, ds_url, dp_url, base_sym, decimals)

    def terminate(self):
        self.stop.set()

    def _bg(self, fn, *args):
        threading.Thread(target=fn, args=args, daemon=True).start()

    def _sse(self, src: str, chain: str, address: str):
        url     = f"{BASE_SSE}?method={src}&chain={chain}&address={address}"
        backoff = 1.0
        while not self.stop.is_set():
            try:
                with requests.get(url, stream=True, timeout=(10, 30)) as r:
                    if r.status_code == 429:
                        retry_after = float(r.headers.get("Retry-After", 30))
                        self.store.record_error(src, "429", f"Rate limited — retry in {retry_after:.0f}s", retry_after)
                        self.stop.wait(retry_after)
                        continue
                    r.raise_for_status()
                    backoff       = 1.0
                    self.store.clear_error(src)
                    last_price_ts = time.time()

                    for raw in r.iter_lines():
                        if self.stop.is_set():
                            break
                        if time.time() - last_price_ts > _SSE_STALL:
                            self.store.record_error(src, "stall", f"No data for {_SSE_STALL:.0f}s — reconnecting")
                            break
                        line = raw.decode() if isinstance(raw, bytes) else raw
                        if not line.startswith("data:"):
                            continue
                        try:
                            msg = json.loads(line[5:].strip())
                            self.store.record(src, float(msg["price"]))
                            last_price_ts = time.time()
                        except Exception:
                            pass

            except requests.exceptions.ReadTimeout:
                self.store.record_error(src, "stall", "Read timeout — reconnecting")
            except Exception as exc:
                self.store.record_error(src, "conn", str(exc)[:80])

            if not self.stop.is_set():
                self.stop.wait(backoff)
                backoff = min(backoff * 2, _MAX_BACKOFF)

    def _poll(self, src: str, interval: float, fn):
        backoff    = 0.0
        err_streak = 0
        while not self.stop.is_set():
            if backoff > 0:
                self.stop.wait(backoff)
                if self.stop.is_set():
                    break
            try:
                fn()
                err_streak = 0
                backoff    = 0.0
                self.store.clear_error(src)
            except RateLimitError as exc:
                err_streak += 1
                backoff     = exc.retry_after
                self.store.record_error(src, "429", f"Rate limited — retry in {backoff:.0f}s", backoff)
                continue
            except Exception as exc:
                err_streak += 1
                backoff     = min(2.0 * (2 ** (err_streak - 1)), _MAX_BACKOFF)
                self.store.record_error(src, "err", str(exc)[:80], backoff)
                continue
            self.stop.wait(interval)

    def _launch(self, chain, address, active, ds_url, dp_url, base_sym, decimals):
        rec      = self.store.record
        dex_chain = "ether" if chain.lower() == "ethereum" else chain.lower()
        is_sol    = chain.lower() == "solana"

        for m in ("token_price", "token_price_beta"):
            if m in active:
                self._bg(self._sse, m, chain, address)

        def dp_fn():
            start = (datetime.datetime.utcnow() - datetime.timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
            r = requests.get(f"{dp_url}/ohlcv", params={"start": start, "interval": "1m", "limit": 2}, timeout=5)
            _check_response(r)
            c = r.json()
            if not c:
                raise ValueError("empty OHLCV response")
            rec("dexpaprika_ohlcv", float(c[-1]["close"]))

        def ds_fn():
            r = requests.get(ds_url, timeout=5)
            _check_response(r)
            d    = r.json()
            pair = d.get("pair") or d["pairs"][0]
            rec("dexscreener", float(pair["priceUsd"]))

        def cb_fn():
            sym = _unwrap(base_sym)
            r   = requests.get(f"https://api.coinbase.com/v2/prices/{sym}-USD/spot", timeout=5)
            _check_response(r)
            rec("coinbase", float(r.json()["data"]["amount"]))

        def bn_fn():
            pair = _binance_pair(base_sym)
            if not pair:
                return
            r = requests.get(f"https://api.binance.com/api/v3/ticker/price?symbol={pair}", timeout=5)
            _check_response(r)
            rec("binance", float(r.json()["price"]))

        def cg_fn():
            platform = CG_PLATFORM.get(chain.lower())
            if not platform:
                return
            r = requests.get(
                f"https://api.coingecko.com/api/v3/simple/token_price/{platform}"
                f"?contract_addresses={address}&vs_currencies=usd", timeout=10)
            _check_response(r)
            for k, v in r.json().items():
                if k.lower() == address.lower():
                    rec("coingecko", float(v["usd"]))
                    return
            raise ValueError("address not in CoinGecko response")

        def jup_fn():
            out = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
            r   = requests.get(
                f"https://api.jup.ag/swap/v1/quote?inputMint={address}&outputMint={out}"
                f"&amount={10**decimals}&slippageBps=50", timeout=5)
            _check_response(r)
            rec("jupiter", float(r.json()["outAmount"]) / 1e6)

        def jupv3_fn():
            r = requests.get(f"https://api.jup.ag/price/v3?ids={address}", timeout=5)
            _check_response(r)
            d = r.json().get(address)
            if not d:
                raise ValueError("address not in Jupiter v3 response")
            rec("jupiter_v3", float(d["usdPrice"]))

        def dt_fn():
            r = requests.get(
                f"https://public-api.dextools.io/trial/v2/token/{dex_chain}/{address}/price",
                headers={"accept": "application/json", "x-api-key": DEXTOOLS_API_KEY, "X-BLOBR-KEY": DEXTOOLS_API_KEY},
                timeout=5)
            _check_response(r)
            d = r.json().get("data")
            if not d or "price" not in d:
                raise ValueError("no price field in DEXTools response")
            rec("dextools", float(d["price"]))

        polls = [
            ("dexpaprika_ohlcv", 15, dp_fn,    bool(dp_url)),
            ("dexscreener",      10, ds_fn,     bool(ds_url)),
            ("coinbase",          3, cb_fn,     True),
            ("binance",           3, bn_fn,     bool(_binance_pair(base_sym))),
            ("coingecko",        20, cg_fn,     bool(CG_PLATFORM.get(chain.lower()))),
            ("jupiter",          10, jup_fn,    is_sol),
            ("jupiter_v3",       10, jupv3_fn,  is_sol),
            ("dextools",         10, dt_fn,     bool(DEXTOOLS_API_KEY)),
        ]
        for src, ivl, fn, cond in polls:
            if src in active and cond:
                self._bg(self._poll, src, ivl, fn)
