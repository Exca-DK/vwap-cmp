import os
from dotenv import load_dotenv

load_dotenv(override=True)

BASE_SSE         = "https://streaming.dexpaprika.com/sse/prices"
CHAIN_DEFAULT    = os.environ.get("CHAIN",   "solana")
ADDRESS_DEFAULT  = os.environ.get("ADDRESS", "So11111111111111111111111111111111111111112")
WINDOW_DEFAULT   = int(os.environ.get("WINDOW_SEC", "120"))
DEXTOOLS_API_KEY = os.environ.get("DEXTOOLS_API_KEY", "")

PROVIDERS = {
    "token_price":      {"label": "DexPaprika legacy SSE",       "color": "#4682b4", "chains": None,       "requires_key": None},
    "token_price_beta": {"label": "DexPaprika VWAP SSE (beta)",  "color": "#ff6347", "chains": None,       "requires_key": None},
    "dexpaprika_ohlcv": {"label": "DexPaprika OHLCV (1m close)", "color": "#4169e1", "chains": None,       "requires_key": None},
    "dexscreener":      {"label": "DexScreener",                  "color": "#2e8b57", "chains": None,       "requires_key": None},
    "coinbase":         {"label": "Coinbase (CEX)",               "color": "#ff8c00", "chains": None,       "requires_key": None},
    "binance":          {"label": "Binance (CEX)",                "color": "#f0b90b", "chains": None,       "requires_key": None},
    "coingecko":        {"label": "CoinGecko",                    "color": "#8dc63f", "chains": None,       "requires_key": None},
    "jupiter":          {"label": "Jupiter swap quote",           "color": "#9370db", "chains": ["solana"], "requires_key": None},
    "jupiter_v3":       {"label": "Jupiter Price v3",             "color": "#ff69b4", "chains": ["solana"], "requires_key": None},
    "dextools":         {"label": "DEXTools API v2",              "color": "#daa520", "chains": None,       "requires_key": "DEXTOOLS_API_KEY"},
}

PROV_ORDER = list(PROVIDERS.keys())

CG_PLATFORM = {
    "ethereum": "ethereum",
    "solana":   "solana",
    "bsc":      "binance-smart-chain",
    "polygon":  "polygon-pos",
    "arbitrum": "arbitrum-one",
    "optimism": "optimistic-ethereum",
    "avalanche":"avalanche",
    "base":     "base",
}

CHAINS = ["ethereum", "solana", "bsc", "polygon", "arbitrum", "optimism", "avalanche", "base"]
