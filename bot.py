import os
import json
import math
import time
import subprocess
from datetime import datetime, timedelta, timezone
import requests
import pandas as pd
import yfinance as yf
from PIL import Image, ImageDraw, ImageFont

# ==========================================
# CONFIGURATION & RISK EXPOSURE CAPS
# ==========================================
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()

SIGNALS_FILE = "signals.json"
LIVE_URL = "https://fxpulse15m.pages.dev"
SIGNAL_EXPIRY_HOURS = 4

MAX_OPEN_POSITIONS = 4
MAX_CURRENCY_EXPOSURE = 2
MAX_NEW_SIGNALS_PER_RUN = 2

PAIRS = {
    # Crypto (24/7)
    "BTC/USD": {"yf": "BTC-USD",  "bybit": "BTCUSDT",  "cat": "CRYPTO"},
    "ETH/USD": {"yf": "ETH-USD",  "bybit": "ETHUSDT",  "cat": "CRYPTO"},
    "SOL/USD": {"yf": "SOL-USD",  "bybit": "SOLUSDT",  "cat": "CRYPTO"},
    "XRP/USD": {"yf": "XRP-USD",  "bybit": "XRPUSDT",  "cat": "CRYPTO"},
    "BNB/USD": {"yf": "BNB-USD",  "bybit": "BNBUSDT",  "cat": "CRYPTO"},

    # Metals & Indices
    "XAU/USD": {"yf": "GC=F",     "bybit": None,       "cat": "METALS_INDICES"},
    "XAG/USD": {"yf": "SI=F",     "bybit": None,       "cat": "METALS_INDICES"},
    "NAS100":  {"yf": "^NDX",     "bybit": None,       "cat": "METALS_INDICES"},
    "US30":    {"yf": "^DJI",     "bybit": None,       "cat": "METALS_INDICES"},

    # Forex Majors & Crosses
    "EUR/USD": {"yf": "EURUSD=X", "bybit": None,       "cat": "FOREX"},
    "GBP/USD": {"yf": "GBPUSD=X", "bybit": None,       "cat": "FOREX"},
    "USD/JPY": {"yf": "USDJPY=X", "bybit": None,       "cat": "FOREX"},
    "AUD/USD": {"yf": "AUDUSD=X", "bybit": None,       "cat": "FOREX"},
    "USD/CAD": {"yf": "USDCAD=X", "bybit": None,       "cat": "FOREX"},
    "GBP/JPY": {"yf": "GBPJPY=X", "bybit": None,       "cat": "FOREX"},
    "EUR/JPY": {"yf": "EURJPY=X", "bybit": None,       "cat": "FOREX"},
    "USD/CHF": {"yf": "USDCHF=X", "bybit": None,       "cat": "FOREX"},
    "NZD/USD": {"yf": "NZDUSD=X", "bybit": None,       "cat": "FOREX"},
    "EUR/GBP": {"yf": "EURGBP=X", "bybit": None,       "cat": "FOREX"},
    "AUD/JPY": {"yf": "AUDJPY=X", "bybit": None,       "cat": "FOREX"},
}


# ==========================================
# CORRELATION & EXPOSURE HELPERS
# ==========================================
def get_pair_currencies(pair: str, cat: str) -> list[str]:
    if cat == "FOREX" and "/" in pair:
        return pair.split("/")
    if pair in ("XAU/USD", "XAG/USD"):
        return [pair.split("/")[0], "USD"]
    if pair in ("US30", "NAS100"):
        return ["US_INDEX", "USD"]
    if cat == "CRYPTO" and "/" in pair:
        return [pair.split("/")[0], "CRYPTO_MKT"]
    return [pair]


def check_exposure_allowed(pair: str, cat: str, active_signals: list) -> tuple[bool, str]:
    if len(active_signals) >= MAX_OPEN_POSITIONS:
        return False, f"Max open positions limit reached ({len(active_signals)}/{MAX_OPEN_POSITIONS})"

    counts = {}
    for s in active_signals:
        s_pair = s.get("pair", "")
        s_cat = PAIRS.get(s_pair, {}).get("cat", "FOREX")
        for cur in get_pair_currencies(s_pair, s_cat):
            counts[cur] = counts.get(cur, 0) + 1

    for cur in get_pair_currencies(pair, cat):
        if cur != "USD" and counts.get(cur, 0) >= MAX_CURRENCY_EXPOSURE:
            return False, f"Max correlated exposure reached for {cur} ({counts[cur]} active)"
        if cur == "USD" and counts.get("USD", 0) >= 3:
            return False, f"Max USD exposure reached ({counts['USD']} active)"

    return True, "Within risk exposure limits"


# ==========================================
# DATA QUALITY, VALIDATION & SEPARATE FEEDS
# ==========================================
def validate_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    df = df[["Open", "High", "Low", "Close", "Volume"]].copy()
    df = df.dropna(subset=["Open", "High", "Low", "Close"])
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df = df[(df["Open"] > 0) & (df["High"] >= df["Low"]) & (df["Close"] > 0)]
    return df


def fetch_yfinance_ohlcv(ticker: str, interval: str, period: str) -> pd.DataFrame:
    try:
        df = yf.download(ticker, interval=interval, period=period, progress=False, auto_adjust=True)
        if df is None or df.empty:
            return pd.DataFrame()
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        if df.index.tz is None:
            df.index = df.index.tz_localize("UTC")
        else:
            df.index = df.index.tz_convert("UTC")
        return validate_ohlcv(df)
    except Exception as e:
        print(f"YF fetch error ({ticker} {interval}): {e}")
        return pd.DataFrame()


def fetch_bybit_ohlcv(symbol: str, interval_min: str, limit: int = 200) -> pd.DataFrame:
    try:
        url = "https://api.bybit.com/v5/market/kline"
        params = {"category": "linear", "symbol": symbol, "interval": interval_min, "limit": limit}
        resp = requests.get(url, params=params, timeout=12)
        if resp.status_code != 200:
            return pd.DataFrame()
        data = resp.json()
        rows = data.get("result", {}).get("list", [])
        if not rows:
            return pd.DataFrame()
        records = []
        for r in reversed(rows):
            ts = pd.to_datetime(int(r[0]), unit="ms", utc=True)
            records.append({
                "Datetime": ts,
                "Open": float(r[1]),
                "High": float(r[2]),
                "Low": float(r[3]),
                "Close": float(r[4]),
                "Volume": float(r[5]),
            })
        df = pd.DataFrame(records).set_index("Datetime")
        return validate_ohlcv(df)
    except Exception as e:
        print(f"Bybit OHLCV error ({symbol}): {e}")
        return pd.DataFrame()


def fetch_crypto_derivatives(symbol: str) -> dict:
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    info = {
        "exchange": "Bybit Linear",
        "timestamp": now_iso,
        "funding_rate": None,
        "open_interest": None,
        "volume_24h": None,
    }
    try:
        resp = requests.get(
            "https://api.bybit.com/v5/market/tickers",
            params={"category": "linear", "symbol": symbol},
            timeout=10,
        )
        if resp.status_code == 200:
            lst = resp.json().get("result", {}).get("list", [])
            if lst:
                item = lst[0]
                if item.get("fundingRate") not in (None, ""):
                    info["funding_rate"] = round(float(item["fundingRate"]) * 100, 4)
                if item.get("openInterestValue") not in (None, ""):
                    info["open_interest"] = round(float(item["openInterestValue"]), 2)
                if item.get("turnover24h") not in (None, ""):
                    info["volume_24h"] = round(float(item["turnover24h"]), 2)
    except Exception as e:
        print(f"Crypto derivatives error ({symbol}): {e}")
    return info


def get_market_feeds(pair: str, cfg: dict) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, str, dict]:
    if cfg["cat"] == "CRYPTO" and cfg["bybit"]:
        df_1h = fetch_bybit_ohlcv(cfg["bybit"], "60", 220)
        df_15m = fetch_bybit_ohlcv(cfg["bybit"], "15", 220)
        df_5m = fetch_bybit_ohlcv(cfg["bybit"], "5", 150)
        deriv = fetch_crypto_derivatives(cfg["bybit"])
        if len(df_15m) >= 80 and len(df_1h) >= 80:
            return df_1h, df_15m, df_5m, f"Bybit Linear ({cfg['bybit']})", {"crypto_metrics": deriv}

    df_1h = fetch_yfinance_ohlcv(cfg["yf"], "1h", "1mo")
    df_15m = fetch_yfinance_ohlcv(cfg["yf"], "15m", "5d")
    df_5m = fetch_yfinance_ohlcv(cfg["yf"], "5m", "2d")
    source_name = f"Yahoo Finance Feed ({cfg['yf']})"
    return df_1h, df_15m, df_5m, source_name, {}


# ==========================================
# TECHNICAL INDICATORS ENGINE
# ==========================================
def compute_indicators(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["EMA20"] = df["Close"].ewm(span=20, adjust=False).mean()
    df["EMA50"] = df["Close"].ewm(span=50, adjust=False).mean()
    df["EMA200"] = df["Close"].ewm(span=200, adjust=False).mean()

    prev_close = df["Close"].shift(1)
    tr = pd.concat([
        df["High"] - df["Low"],
        (df["High"] - prev_close).abs(),
        (df["Low"] - prev_close).abs(),
    ], axis=1).max(axis=1)
    df["ATR"] = tr.rolling(14).mean()
    df["ATR_MA50"] = df["ATR"].rolling(50).mean()

    delta = df["Close"].diff()
    gain = delta.clip(lower=0).rolling(14).mean()
    loss = (-delta.clip(upper=0)).rolling(14).mean()
    rs = gain / loss.replace(0, 1e-9)
    df["RSI"] = 100 - (100 / (1 + rs))

    ema12 = df["Close"].ewm(span=12, adjust=False).mean()
    ema26 = df["Close"].ewm(span=26, adjust=False).mean()
    df["MACD"] = ema12 - ema26
    df["MACD_SIGNAL"] = df["MACD"].ewm(span=9, adjust=False).mean()
    df["MACD_HIST"] = df["MACD"] - df["MACD_SIGNAL"]

    bb_mid = df["Close"].rolling(20).mean()
    bb_std = df["Close"].rolling(20).std()
    df["BB_UPPER"] = bb_mid + 2 * bb_std
    df["BB_LOWER"] = bb_mid - 2 * bb_std
    df["BB_WIDTH"] = (df["BB_UPPER"] - df["BB_LOWER"]) / bb_mid.replace(0, 1e-9)

    up_move = df["High"].diff()
    down_move = -df["Low"].diff()
    plus_dm = up_move.where((up_move > down_move) & (up_move > 0), 0.0)
    minus_dm = down_move.where((down_move > up_move) & (down_move > 0), 0.0)
    atr_smooth = tr.ewm(alpha=1 / 14, adjust=False).mean().replace(0, 1e-9)
    plus_di = 100 * (plus_dm.ewm(alpha=1 / 14, adjust=False).mean() / atr_smooth)
    minus_di = 100 * (minus_dm.ewm(alpha=1 / 14, adjust=False).mean() / atr_smooth)
    dx = (100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, 1e-9))
    df["ADX"] = dx.ewm(alpha=1 / 14, adjust=False).mean()

    tp = (df["High"] + df["Low"] + df["Close"]) / 3.0
    vol = df["Volume"].replace(0, 1)
    df["VWAP"] = (tp * vol).rolling(24).sum() / vol.rolling(24).sum()
    return df


def get_decimals(price: float) -> int:
    if price >= 1000:
        return 2
    if price >= 10:
        return 3
    if price >= 1:
        return 4
    return 5


# ==========================================
# FOREX SESSION & CURRENCY STRENGTH
# ==========================================
def get_forex_session_context(cat: str) -> tuple[str, bool, str]:
    now_utc = datetime.now(timezone.utc)
    if cat == "CRYPTO":
        return "24/7 Global Crypto", True, "Active 24/7 liquidity"

    h = now_utc.hour
    if h == 21 or (h == 22 and now_utc.minute < 30):
        return "Daily Rollover", False, "Wide rollover spreads — trading paused"
    if 13 <= h < 17:
        return "London / NY Overlap", True, "Peak institutional liquidity"
    if 7 <= h < 13:
        return "London Session", True, "High European session liquidity"
    if 17 <= h < 21:
        return "New York Session", True, "Active US session flow"
    return "Asian Session", True, "Moderate liquidity — tighter range awareness"


def compute_currency_strength(pair_returns: dict) -> dict:
    scores = {c: [] for c in ("USD", "EUR", "GBP", "JPY", "AUD", "CAD", "CHF", "NZD")}
    for pair, ret in pair_returns.items():
        if "/" not in pair:
            continue
        base, quote = pair.split("/")
        if base in scores and quote in scores:
            scores[base].append(ret)
            scores[quote].append(-ret)
    return {k: round(sum(v) / len(v), 3) if v else 0.0 for k, v in scores.items()}


# ==========================================
# INTELLIGENT MARKET REGIME DETECTION
# ==========================================
def detect_market_regime(df_15m: pd.DataFrame) -> dict:
    c = df_15m.iloc[-2]
    adx = float(c["ADX"]) if not math.isnan(c["ADX"]) else 18.0
    atr = float(c["ATR"])
    atr_ma = float(c["ATR_MA50"]) if not math.isnan(c["ATR_MA50"]) and c["ATR_MA50"] > 0 else atr
    atr_ratio = atr / atr_ma if atr_ma > 0 else 1.0

    bb_w = float(c["BB_WIDTH"]) if not math.isnan(c["BB_WIDTH"]) else 0.01
    bb_w_prev = float(df_15m["BB_WIDTH"].iloc[-12:-2].mean()) if len(df_15m) > 15 else bb_w

    close = float(c["Close"])
    ema20 = float(c["EMA20"])
    ema50 = float(c["EMA50"])

    box_high = float(df_15m["High"].iloc[-22:-2].max())
    box_low = float(df_15m["Low"].iloc[-22:-2].min())

    if atr_ratio > 2.2:
        return {
            "regime": "HIGH_VOLATILITY",
            "label": "High Volatility",
            "adx": round(adx, 1),
            "atr_ratio": round(atr_ratio, 2),
            "strategy_route": "LIQUIDITY_REVERSAL",
        }

    if (close > box_high or close < box_low) and atr_ratio >= 1.15 and bb_w >= bb_w_prev * 1.08:
        return {
            "regime": "BREAKOUT",
            "label": "Breakout Market",
            "adx": round(adx, 1),
            "atr_ratio": round(atr_ratio, 2),
            "strategy_route": "RANGE_BREAKOUT",
        }

    if atr_ratio < 0.60 and adx < 18:
        return {
            "regime": "LOW_VOLATILITY",
            "label": "Low Volatility",
            "adx": round(adx, 1),
            "atr_ratio": round(atr_ratio, 2),
            "strategy_route": "WAIT",
        }

    ema_bull = close > ema20 > ema50
    ema_bear = close < ema20 < ema50
    if adx >= 22.0 and (ema_bull or ema_bear):
        return {
            "regime": "TRENDING",
            "label": "Trending Market",
            "adx": round(adx, 1),
            "atr_ratio": round(atr_ratio, 2),
            "strategy_route": "TREND_CONTINUATION",
        }

    if adx < 21.0 and 0.65 <= atr_ratio <= 1.45:
        return {
            "regime": "RANGING",
            "label": "Ranging Market",
            "adx": round(adx, 1),
            "atr_ratio": round(atr_ratio, 2),
            "strategy_route": "LIQUIDITY_REVERSAL",
        }

    return {
        "regime": "CHOPPY",
        "label": "Unclear / Choppy",
        "adx": round(adx, 1),
        "atr_ratio": round(atr_ratio, 2),
        "strategy_route": "WAIT",
    }


# ==========================================
# THREE INDEPENDENT STRATEGY ENGINES + SCORING
# ==========================================
def evaluate_pair(
    pair: str,
    cfg: dict,
    btc_bias: str,
    currency_strength: dict,
) -> dict:
    now_utc = datetime.now(timezone.utc)
    now_str = now_utc.strftime("%Y-%m-%d %H:%M UTC")
    session_name, session_ok, session_note = get_forex_session_context(cfg["cat"])

    df_1h, df_15m, df_5m, data_source, extra_ctx = get_market_feeds(pair, cfg)

    if len(df_1h) < 80 or len(df_15m) < 80:
        return {
            "pair": pair,
            "decision": "WAIT",
            "regime": "DATA_UNAVAILABLE",
            "strategy": "None",
            "score": 0,
            "wait_reason": "Insufficient or delayed historical candles from feed",
            "data_source": data_source,
            "updated_at": now_str,
        }

    last_candle_age = (now_utc - df_15m.index[-1]).total_seconds() / 60.0
    if last_candle_age > 45 and cfg["cat"] == "CRYPTO":
        return {
            "pair": pair,
            "decision": "WAIT",
            "regime": "STALE_DATA",
            "strategy": "None",
            "score": 0,
            "wait_reason": f"Stale market feed ({int(last_candle_age)}m old)",
            "data_source": data_source,
            "updated_at": now_str,
        }

    if not session_ok:
        return {
            "pair": pair,
            "decision": "WAIT",
            "regime": "ROLLOVER_SPREAD",
            "strategy": "None",
            "score": 0,
            "wait_reason": session_note,
            "data_source": data_source,
            "updated_at": now_str,
        }

    df_1h = compute_indicators(df_1h)
    df_15m = compute_indicators(df_15m)

    df_4h = df_1h.resample("4h").agg({
        "Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"
    }).dropna()

    regime_info = detect_market_regime(df_15m)
    route = regime_info["strategy_route"]

    # Exact closed 15M candle (-2) that triggered the setup
    signal_candle_ts = df_15m.index[-2]
    c_closed = df_15m.iloc[-2]
    c_prev = df_15m.iloc[-3]
    price = float(df_15m["Close"].iloc[-1])
    atr = float(c_closed["ATR"])
    if atr <= 0 or math.isnan(atr):
        return {
            "pair": pair,
            "decision": "WAIT",
            "regime": regime_info["label"],
            "strategy": "None",
            "score": 0,
            "wait_reason": "ATR volatility metric unavailable",
            "data_source": data_source,
            "updated_at": now_str,
        }

    decimals = get_decimals(price)

    bias_4h = "BUY" if len(df_4h) > 5 and float(df_4h["Close"].iloc[-1]) > float(df_4h["Close"].iloc[-6]) else "SELL"
    bias_1h = "BUY" if float(df_1h["Close"].iloc[-2]) > float(df_1h["EMA50"].iloc[-2]) else "SELL"
    bias_15m = "BUY" if float(c_closed["Close"]) > float(c_closed["EMA50"]) else "SELL"

    if route == "WAIT":
        return {
            "pair": pair,
            "decision": "WAIT",
            "regime": regime_info["label"],
            "strategy": "No Strategy (Regime Filter)",
            "score": 38,
            "wait_reason": f"{regime_info['label']} (ADX {regime_info['adx']}, ATR Ratio {regime_info['atr_ratio']}x) — awaiting structure",
            "data_source": data_source,
            "updated_at": now_str,
        }

    confirmations = []
    conflicts = []
    pts_structure = 0
    pts_trend = 0
    pts_liquidity = 0
    pts_bos = 0
    pts_zone = 0
    pts_momentum = 0
    pts_volume = 0
    pts_context = 0

    direction = None
    strategy_name = ""
    sl = 0.0
    tp1 = 0.0
    tp2 = 0.0
    invalidation_price = 0.0
    invalidation_reason = ""

    rsi = float(c_closed["RSI"])
    macd_hist = float(c_closed["MACD_HIST"])
    macd_prev = float(c_prev["MACD_HIST"])
    ema20 = float(c_closed["EMA20"])

    bull_fvg = any(float(df_15m["Low"].iloc[i]) > float(df_15m["High"].iloc[i - 2]) for i in range(len(df_15m) - 8, len(df_15m) - 1))
    bear_fvg = any(float(df_15m["High"].iloc[i]) < float(df_15m["Low"].iloc[i - 2]) for i in range(len(df_15m) - 8, len(df_15m) - 1))

    # ==========================================================
    # STRATEGY A: TREND CONTINUATION
    # ==========================================================
    if route == "TREND_CONTINUATION":
        strategy_name = "Strategy A: Trend Continuation"
        if bias_1h == "BUY" and bias_15m == "BUY":
            direction = "BUY"
            pts_structure = 18
            confirmations.append("1H & 15M Bullish EMA Trend Alignment")
            if bias_4h == "BUY":
                pts_trend = 15
                confirmations.append("4H Macro Trend Aligned")
            else:
                pts_trend = 7
                conflicts.append("4H Counter-Trend Pullback")

            if bull_fvg:
                pts_zone = 10
                confirmations.append("Bullish FVG Retest Zone")
            elif abs(price - ema20) <= 1.2 * atr:
                pts_zone = 9
                confirmations.append("EMA20 Discount Pullback Zone")
            else:
                pts_zone = 3
                conflicts.append("Price slightly extended from EMA20")

            swing_hi = float(df_15m["High"].iloc[-12:-3].max())
            if float(df_15m["High"].iloc[-4:-1].max()) >= swing_hi:
                pts_bos = 14
                confirmations.append("15M Bullish BOS Confirmed")
            else:
                pts_bos = 6

            swing_lo = float(df_15m["Low"].iloc[-14:-1].min())
            pts_liquidity = 11 if swing_lo <= float(df_15m["Low"].iloc[-28:-14].min()) + 0.4 * atr else 7
            if pts_liquidity >= 11:
                confirmations.append("Internal Liquidity Swept on Pullback")

            if 42 <= rsi <= 68 and macd_hist >= macd_prev:
                pts_momentum = 10
                confirmations.append(f"RSI ({round(rsi,1)}) & MACD Momentum Rising")
            else:
                pts_momentum = 4
                conflicts.append("Momentum still building")

            sl = round(min(swing_lo - 0.45 * atr, price - 1.4 * atr), decimals)
            risk = price - sl
            tp1 = round(price + 2.0 * risk, decimals)
            tp2 = round(max(float(df_1h["High"].iloc[-24:-1].max()), price + 3.0 * risk), decimals)
            invalidation_price = sl
            invalidation_reason = f"15M candle close below HL ({sl})"

        elif bias_1h == "SELL" and bias_15m == "SELL":
            direction = "SELL"
            pts_structure = 18
            confirmations.append("1H & 15M Bearish EMA Trend Alignment")
            if bias_4h == "SELL":
                pts_trend = 15
                confirmations.append("4H Macro Trend Aligned")
            else:
                pts_trend = 7
                conflicts.append("4H Counter-Trend Bounce")

            if bear_fvg:
                pts_zone = 10
                confirmations.append("Bearish FVG Retest Zone")
            elif abs(price - ema20) <= 1.2 * atr:
                pts_zone = 9
                confirmations.append("EMA20 Premium Pullback Zone")
            else:
                pts_zone = 3
                conflicts.append("Price slightly extended from EMA20")

            swing_lo = float(df_15m["Low"].iloc[-12:-3].min())
            if float(df_15m["Low"].iloc[-4:-1].min()) <= swing_lo:
                pts_bos = 14
                confirmations.append("15M Bearish BOS Confirmed")
            else:
                pts_bos = 6

            swing_hi = float(df_15m["High"].iloc[-14:-1].max())
            pts_liquidity = 11 if swing_hi >= float(df_15m["High"].iloc[-28:-14].max()) - 0.4 * atr else 7
            if pts_liquidity >= 11:
                confirmations.append("Internal Buy-Side Liquidity Swept")

            if 32 <= rsi <= 58 and macd_hist <= macd_prev:
                pts_momentum = 10
                confirmations.append(f"RSI ({round(rsi,1)}) & MACD Bearish Momentum")
            else:
                pts_momentum = 4
                conflicts.append("Downward momentum still developing")

            sl = round(max(swing_hi + 0.45 * atr, price + 1.4 * atr), decimals)
            risk = sl - price
            tp1 = round(price - 2.0 * risk, decimals)
            tp2 = round(min(float(df_1h["Low"].iloc[-24:-1].min()), price - 3.0 * risk), decimals)
            invalidation_price = sl
            invalidation_reason = f"15M candle close above LH ({sl})"

    # ==========================================================
    # STRATEGY B: LIQUIDITY REVERSAL
    # ==========================================================
    elif route == "LIQUIDITY_REVERSAL":
        strategy_name = "Strategy B: Liquidity Reversal"
        prior_low = float(df_15m["Low"].iloc[-36:-10].min())
        prior_high = float(df_15m["High"].iloc[-36:-10].max())
        recent_low = float(df_15m["Low"].iloc[-10:-1].min())
        recent_high = float(df_15m["High"].iloc[-10:-1].max())

        if recent_low <= prior_low + 0.25 * atr and price > prior_low and float(c_closed["Close"]) > float(c_closed["Open"]):
            direction = "BUY"
            pts_liquidity = 15
            confirmations.append(f"Sell-Side Liquidity Sweep below {round(prior_low, decimals)}")
            pts_structure = 16
            pts_trend = 12 if bias_1h == "BUY" else 6
            if bias_1h != "BUY":
                conflicts.append("Counter to 1H EMA50 slope (Reversal play)")

            local_hi = float(df_15m["High"].iloc[-8:-2].max())
            if float(c_closed["Close"]) > local_hi or bull_fvg:
                pts_bos = 14
                pts_zone = 9
                confirmations.append("15M Bullish CHoCH + FVG Displacement")
            else:
                pts_bos = 7
                pts_zone = 6

            if rsi <= 46 and macd_hist > macd_prev:
                pts_momentum = 10
                confirmations.append(f"Oversold Reversal Momentum (RSI {round(rsi,1)})")
            else:
                pts_momentum = 5

            sl = round(min(recent_low - 0.5 * atr, price - 1.4 * atr), decimals)
            risk = price - sl
            tp1 = round(price + 2.0 * risk, decimals)
            tp2 = round(max(prior_high, price + 3.0 * risk), decimals)
            invalidation_price = sl
            invalidation_reason = f"New low below sweep wick ({sl})"

        elif recent_high >= prior_high - 0.25 * atr and price < prior_high and float(c_closed["Close"]) < float(c_closed["Open"]):
            direction = "SELL"
            pts_liquidity = 15
            confirmations.append(f"Buy-Side Liquidity Sweep above {round(prior_high, decimals)}")
            pts_structure = 16
            pts_trend = 12 if bias_1h == "SELL" else 6
            if bias_1h != "SELL":
                conflicts.append("Counter to 1H EMA50 slope (Reversal play)")

            local_lo = float(df_15m["Low"].iloc[-8:-2].min())
            if float(c_closed["Close"]) < local_lo or bear_fvg:
                pts_bos = 14
                pts_zone = 9
                confirmations.append("15M Bearish CHoCH + FVG Displacement")
            else:
                pts_bos = 7
                pts_zone = 6

            if rsi >= 54 and macd_hist < macd_prev:
                pts_momentum = 10
                confirmations.append(f"Overbought Reversal Momentum (RSI {round(rsi,1)})")
            else:
                pts_momentum = 5

            sl = round(max(recent_high + 0.5 * atr, price + 1.4 * atr), decimals)
            risk = sl - price
            tp1 = round(price - 2.0 * risk, decimals)
            tp2 = round(min(prior_low, price - 3.0 * risk), decimals)
            invalidation_price = sl
            invalidation_reason = f"New high above sweep wick ({sl})"

    # ==========================================================
    # STRATEGY C: RANGE BREAKOUT
    # ==========================================================
    elif route == "RANGE_BREAKOUT":
        strategy_name = "Strategy C: Range Breakout"
        box_high = float(df_15m["High"].iloc[-22:-3].max())
        box_low = float(df_15m["Low"].iloc[-22:-3].min())
        close_c = float(c_closed["Close"])
        body_c = abs(close_c - float(c_closed["Open"]))
        range_c = max(float(c_closed["High"] - c_closed["Low"]), 1e-9)

        if close_c > box_high and (body_c / range_c) >= 0.55:
            direction = "BUY"
            pts_bos = 15
            pts_structure = 17
            confirmations.append(f"Decisive 15M Breakout Close above {round(box_high, decimals)}")
            pts_trend = 14 if bias_1h == "BUY" else 8
            pts_liquidity = 12
            pts_zone = 9 if abs(price - box_high) <= 1.2 * atr else 4
            if pts_zone == 4:
                conflicts.append("Breakout extended beyond ideal retest zone")
            pts_momentum = 10 if rsi < 74 and macd_hist > macd_prev else 5

            sl = round(max(box_high - 0.8 * atr, price - 1.5 * atr), decimals)
            risk = price - sl
            tp1 = round(price + 2.0 * risk, decimals)
            tp2 = round(price + 3.0 * risk, decimals)
            invalidation_price = sl
            invalidation_reason = f"Failed breakout — close back inside range ({sl})"

        elif close_c < box_low and (body_c / range_c) >= 0.55:
            direction = "SELL"
            pts_bos = 15
            pts_structure = 17
            confirmations.append(f"Decisive 15M Breakdown Close below {round(box_low, decimals)}")
            pts_trend = 14 if bias_1h == "SELL" else 8
            pts_liquidity = 12
            pts_zone = 9 if abs(price - box_low) <= 1.2 * atr else 4
            if pts_zone == 4:
                conflicts.append("Breakdown extended beyond ideal retest zone")
            pts_momentum = 10 if rsi > 26 and macd_hist < macd_prev else 5

            sl = round(min(box_low + 0.8 * atr, price + 1.5 * atr), decimals)
            risk = sl - price
            tp1 = round(price - 2.0 * risk, decimals)
            tp2 = round(price - 3.0 * risk, decimals)
            invalidation_price = sl
            invalidation_reason = f"Failed breakdown — close back inside range ({sl})"

    if not direction:
        return {
            "pair": pair,
            "decision": "WAIT",
            "regime": regime_info["label"],
            "strategy": strategy_name or "Regime Scanner",
            "score": 48,
            "wait_reason": f"In {regime_info['label']}, awaiting clear trigger/retest confirmation",
            "data_source": data_source,
            "updated_at": now_str,
        }

    # ==========================================================
    # VOLUME / FLOW (10 pts) & MARKET CONTEXT (5 pts)
    # ==========================================================
    if cfg["cat"] == "CRYPTO":
        vol_now = float(c_closed["Volume"])
        vol_avg = float(df_15m["Volume"].iloc[-22:-2].mean())
        if vol_avg > 0 and vol_now >= vol_avg:
            pts_volume = 9
            confirmations.append("Above-Average Exchange Spot/Perp Volume")
        else:
            pts_volume = 5

        if pair != "BTC/USD":
            if btc_bias == direction:
                pts_context = 5
                confirmations.append(f"Aligned with BTC Market Direction ({btc_bias})")
            else:
                pts_context = 1
                conflicts.append(f"Diverges from BTC Direction ({btc_bias})")
        else:
            pts_context = 5

    elif cfg["cat"] == "FOREX" and "/" in pair:
        pts_volume = 7 if session_name in ("London / NY Overlap", "London Session", "New York Session") else 4
        base_c, quote_c = pair.split("/")
        b_str = currency_strength.get(base_c, 0.0)
        q_str = currency_strength.get(quote_c, 0.0)
        if (direction == "BUY" and b_str >= q_str) or (direction == "SELL" and b_str <= q_str):
            pts_context = 5
            confirmations.append(f"{session_name} + Currency Strength ({base_c} vs {quote_c})")
        else:
            pts_context = 2
            conflicts.append(f"Currency strength divergence ({base_c} vs {quote_c})")

    else:
        pts_volume = 7 if session_name in ("London / NY Overlap", "London Session", "New York Session") else 4
        pts_context = 5 if bias_4h == direction else 3
        confirmations.append(f"{session_name} Institutional Flow")

    total_score = min(100, pts_structure + pts_trend + pts_liquidity + pts_bos + pts_zone + pts_momentum + pts_volume + pts_context)

    sl_dist = abs(price - sl)
    tp1_dist = abs(tp1 - price)
    rr_val = round(tp1_dist / sl_dist, 2) if sl_dist > 0 else 0.0
    if rr_val < 1.95:
        return {
            "pair": pair,
            "decision": "WAIT",
            "regime": regime_info["label"],
            "strategy": strategy_name,
            "score": total_score,
            "wait_reason": f"Insufficient Risk-to-Reward ({rr_val}:1 < 2.0:1)",
            "data_source": data_source,
            "updated_at": now_str,
        }

    if total_score < 70:
        return {
            "pair": pair,
            "decision": "WAIT",
            "regime": regime_info["label"],
            "strategy": strategy_name,
            "score": total_score,
            "wait_reason": f"Score {total_score}/100 below 70 threshold ({', '.join(conflicts) if conflicts else 'weak confluence'})",
            "data_source": data_source,
            "updated_at": now_str,
        }

    entry = round(price, decimals)
    pips_sl = round(abs(entry - sl), decimals)
    pips_tp1 = round(abs(tp1 - entry), decimals)
    expires_at = (now_utc + timedelta(hours=SIGNAL_EXPIRY_HOURS)).strftime("%Y-%m-%d %H:%M UTC")
    sparkline = [float(x) for x in df_15m["Close"].iloc[-24:].tolist()]

    # Save exact Signal Candle timestamp, OHLC, and surrounding 35 candles for visual inspection
    signal_candle_time = signal_candle_ts.strftime("%Y-%m-%d %H:%M UTC")
    signal_candle_unix = int(signal_candle_ts.timestamp())
    signal_candle_ohlc = {
        "open": round(float(c_closed["Open"]), decimals),
        "high": round(float(c_closed["High"]), decimals),
        "low": round(float(c_closed["Low"]), decimals),
        "close": round(float(c_closed["Close"]), decimals),
    }
    candles_window = [
        {
            "t": int(ts.timestamp()),
            "o": round(float(r["Open"]), decimals),
            "h": round(float(r["High"]), decimals),
            "l": round(float(r["Low"]), decimals),
            "c": round(float(r["Close"]), decimals),
        }
        for ts, r in df_15m.iloc[-35:].iterrows()
    ]

    return {
        "id": f"{pair.replace('/', '')}_{now_utc.strftime('%Y%m%d%H%M')}",
        "pair": pair,
        "category": cfg["cat"],
        "timeframe": "15M",
        "type": direction,
        "decision": direction,
        "strategy": strategy_name,
        "regime": regime_info["label"],
        "score": total_score,
        "confidence": total_score,
        "entry": entry,
        "sl": sl,
        "pips_sl": pips_sl,
        "tp1": tp1,
        "pips_tp1": pips_tp1,
        "tp2": tp2,
        "rr_ratio": "1:2",
        "reason": f"[{regime_info['label']} • {strategy_name}] " + " + ".join(confirmations[:3]),
        "confirmations": confirmations,
        "conflicts": conflicts if conflicts else ["No major conflicting factors"],
        "invalidation_price": invalidation_price,
        "invalidation_reason": invalidation_reason,
        "data_source": data_source,
        "session": session_name,
        "signal_candle_time": signal_candle_time,
        "signal_candle_unix": signal_candle_unix,
        "signal_candle_ohlc": signal_candle_ohlc,
        "candles": candles_window,
        "created_at": now_str,
        "expires_at": expires_at,
        "status": "ACTIVE",
        "sparkline": sparkline,
        **extra_ctx,
    }


# ==========================================
# GROQ AI QUANTITATIVE VALIDATION
# ==========================================
def verify_with_groq(setup: dict) -> tuple[bool, int, str]:
    if not GROQ_API_KEY:
        return True, setup["score"], "Verified by Multi-Regime Quantitative Engine"

    payload_view = {k: v for k, v in setup.items() if k not in ("sparkline", "id", "candles")}
    prompt = (
        "You are a Senior Quantitative Forex & Crypto Risk Analyst. "
        "Review this candidate setup (Regime, Strategy, Score, Confirmations, Conflicts, 1:2 R:R). "
        "Approve valid setups (score >= 70) unless severe structural conflict exists. "
        "Respond ONLY in valid JSON: "
        '{"approved": true/false, "adjusted_score": integer, "note": "1-sentence institutional verdict"}.\n\n'
        f"{json.dumps(payload_view, indent=2)}"
    )

    try:
        resp = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {GROQ_API_KEY}",
                "Content-Type": "application/json",
            },
            json={
                "model": "llama-3.3-70b-versatile",
                "messages": [
                    {"role": "system", "content": "Output valid JSON only."},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.15,
                "max_tokens": 160,
                "response_format": {"type": "json_object"},
            },
            timeout=25,
        )
        if resp.status_code != 200:
            return True, setup["score"], "Multi-Regime Quantitative Engine Confirmed"

        parsed = json.loads(resp.json()["choices"][0]["message"]["content"])
        approved = bool(parsed.get("approved", True))
        adj_score = max(0, min(100, int(parsed.get("adjusted_score", setup["score"]))))
        note = str(parsed.get("note", "Clean regime alignment & risk structure."))
        return (approved and adj_score >= 70), adj_score, note
    except Exception as e:
        print(f"Groq validation fallback: {e}")
        return True, setup["score"], "Multi-Regime Quantitative Engine Confirmed"


# ==========================================
# AUTO SHORTS / REELS VIDEO GENERATOR
# ==========================================
def generate_signal_video(sig: dict, output_mp4: str = "signal_video.mp4") -> str | None:
    try:
        W, H = 1080, 1920
        bg_color = (10, 15, 28)
        card_bg = (18, 26, 46)
        border_col = (42, 58, 92)
        is_buy = sig["type"] == "BUY"
        accent = (16, 185, 129) if is_buy else (239, 68, 68)

        try:
            font_xl = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 62)
            font_lg = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 46)
            font_md = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 34)
            font_sm = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 26)
        except Exception:
            font_xl = font_lg = font_md = font_sm = ImageFont.load_default()

        os.makedirs("frames", exist_ok=True)
        total_frames = 60
        spark = sig.get("sparkline", [sig["entry"]] * 20)
        s_min, s_max = min(spark), max(spark)
        s_span = (s_max - s_min) if (s_max - s_min) > 0 else 1.0

        for f_idx in range(total_frames):
            img = Image.new("RGB", (W, H), bg_color)
            draw = ImageDraw.Draw(img)

            for gx in range(0, W, 90):
                draw.line([(gx, 0), (gx, H)], fill=(18, 25, 42), width=1)
            for gy in range(0, H, 90):
                draw.line([(0, gy), (W, gy)], fill=(18, 25, 42), width=1)

            draw.text((W // 2, 105), f"{sig['regime'].upper()} • AI QUANT SCANNER", fill=(148, 163, 184), font=font_md, anchor="mm")
            draw.text((W // 2, 180), f"{sig['pair']} {sig['type']} (15M)", fill=accent, font=font_xl, anchor="mm")

            draw.rounded_rectangle([90, 250, 990, 540], radius=28, fill=card_bg, outline=border_col, width=3)
            visible_pts = max(2, int((f_idx + 1) / total_frames * len(spark)))
            pts = []
            for idx in range(visible_pts):
                px = 140 + int(idx / max(1, len(spark) - 1) * 800)
                norm_y = (spark[idx] - s_min) / s_span
                py = 485 - int(norm_y * 175)
                pts.append((px, py))
            if len(pts) >= 2:
                draw.line(pts, fill=accent, width=8)

            draw.rounded_rectangle([90, 590, 990, 1630], radius=32, fill=card_bg, outline=border_col, width=3)
            draw.text((140, 670), f"{sig['pair']}  •  {sig['strategy'].split(':')[-1].strip()}", fill=(255, 255, 255), font=font_md, anchor="lm")

            badge_text = f"▲ {sig['type']}" if is_buy else f"▼ {sig['type']}"
            draw.rounded_rectangle([740, 630, 940, 710], radius=16, fill=accent)
            draw.text((840, 670), badge_text, fill=(255, 255, 255), font=font_md, anchor="mm")

            rows = [
                ("ENTRY ZONE", f"{sig['entry']}", (56, 189, 248)),
                (f"STOP LOSS (-{sig['pips_sl']})", f"{sig['sl']}", (248, 113, 113)),
                (f"TAKE PROFIT 1 (+{sig['pips_tp1']} • 1:2 R:R)", f"{sig['tp1']}", (52, 211, 153)),
                ("TAKE PROFIT 2 (LIQUIDITY)", f"{sig['tp2']}", (52, 211, 153)),
            ]
            y_pos = 760
            for label, val, col in rows:
                draw.rounded_rectangle([135, y_pos, 945, y_pos + 155], radius=20, fill=(13, 20, 36), outline=border_col, width=2)
                draw.text((165, y_pos + 42), label, fill=(148, 163, 184), font=font_sm, anchor="lm")
                draw.text((165, y_pos + 105), val, fill=col, font=font_lg, anchor="lm")
                y_pos += 180

            score = sig.get("score", 78)
            draw.text((140, 1525), f"Analysis Score: {score}/100", fill=(226, 232, 240), font=font_sm, anchor="lm")
            draw.rounded_rectangle([140, 1560, 940, 1585], radius=12, fill=(30, 41, 59))
            fill_w = 140 + int(800 * (score / 100.0))
            draw.rounded_rectangle([140, 1560, fill_w, 1585], radius=12, fill=accent)

            draw.rounded_rectangle([90, 1680, 990, 1790], radius=24, fill=card_bg, outline=border_col, width=2)
            draw.text((W // 2, 1735), "FXPULSE15M.PAGES.DEV • LIVE TERMINAL", fill=(255, 255, 255), font=font_md, anchor="mm")

            img.save(f"frames/frame_{f_idx:03d}.png")

        subprocess.run(
            [
                "ffmpeg", "-y", "-framerate", "15",
                "-i", "frames/frame_%03d.png",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                output_mp4,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=True,
        )
        return output_mp4
    except Exception as e:
        print(f"Video generation error: {e}")
        return None


# ==========================================
# TELEGRAM DELIVERY
# ==========================================
def send_telegram_signal(sig: dict):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return

    is_buy = sig["type"] == "BUY"
    emoji = "🟢" if is_buy else "🔴"
    pair_tag = "#" + sig["pair"].replace("/", "")

    caption_text = (
        f"{emoji} <b>{sig['type']} — {sig['pair']} (15M)</b>\n"
        f"🧭 <b>Regime:</b> {sig['regime']} | <b>{sig['strategy']}</b>\n"
        f"🕯️ <b>Signal Candle:</b> <code>{sig.get('signal_candle_time', sig['created_at'])}</code>\n\n"
        f"🎯 <b>Entry Zone:</b> <code>{sig['entry']}</code>\n"
        f"🛑 <b>Stop Loss:</b> <code>{sig['sl']}</code> (-{sig['pips_sl']})\n"
        f"✅ <b>Take Profit 1 (1:2 R:R):</b> <code>{sig['tp1']}</code> (+{sig['pips_tp1']})\n"
        f"🚀 <b>Take Profit 2:</b> <code>{sig['tp2']}</code>\n\n"
        f"📊 <b>Analysis Score:</b> {sig['score']}/100\n"
        f"✔️ <b>Confirmations:</b> {', '.join(sig['confirmations'][:3])}\n"
        f"⚠️ <b>Conflicts:</b> {', '.join(sig['conflicts'][:2])}\n"
        f"❌ <b>Invalidation:</b> {sig['invalidation_reason']}\n"
        f"⏳ <b>Expires:</b> {sig['expires_at']} | <b>Source:</b> {sig['data_source']}\n\n"
        f"📈 <b>Inspect Exact Candle & Risk Calculator:</b> {LIVE_URL}"
    )

    requests.post(
        f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
        json={
            "chat_id": TELEGRAM_CHAT_ID,
            "text": caption_text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        timeout=20,
    )

    video_path = generate_signal_video(sig)
    if video_path and os.path.exists(video_path):
        video_caption = (
            f"🎬 <b>{sig['pair']} {sig['type']} • {sig['regime']} ({sig['score']}/100)</b>\n\n"
            f"{pair_tag} #{sig['type']} #FXPulse15M #ForexSignals #CryptoTrading\n"
            f"📊 Live Dashboard: {LIVE_URL}"
        )
        with open(video_path, "rb") as vf:
            requests.post(
                f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendVideo",
                data={
                    "chat_id": TELEGRAM_CHAT_ID,
                    "caption": video_caption,
                    "parse_mode": "HTML",
                },
                files={"video": vf},
                timeout=60,
            )


def send_telegram_update(msg: str):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return
    requests.post(
        f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
        json={"chat_id": TELEGRAM_CHAT_ID, "text": msg, "parse_mode": "HTML"},
        timeout=15,
    )


# ==========================================
# FULL CANDLE-BY-CANDLE LIFECYCLE TRACKER
# ==========================================
def load_database() -> dict:
    if not os.path.exists(SIGNALS_FILE):
        return {"updated_at": "", "signals": [], "market_scan": [], "performance": {}}
    try:
        with open(SIGNALS_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, list):
            return {"updated_at": "", "signals": raw, "market_scan": [], "performance": {}}
        raw.setdefault("signals", [])
        raw.setdefault("market_scan", [])
        raw.setdefault("performance", {})
        return raw
    except Exception as e:
        print(f"DB load error: {e}")
        return {"updated_at": "", "signals": [], "market_scan": [], "performance": {}}


def update_signal_lifecycles(signals: list) -> list:
    now_utc = datetime.now(timezone.utc)
    now_str = now_utc.strftime("%Y-%m-%d %H:%M UTC")

    for sig in signals:
        if sig.get("status") != "ACTIVE":
            continue

        pair = sig.get("pair")
        cfg = PAIRS.get(pair)
        if not cfg:
            continue

        created_dt = None
        if sig.get("created_at"):
            try:
                created_dt = datetime.strptime(sig["created_at"], "%Y-%m-%d %H:%M UTC").replace(tzinfo=timezone.utc)
            except Exception:
                created_dt = None

        df_15m = fetch_bybit_ohlcv(cfg["bybit"], "15", 60) if (cfg["cat"] == "CRYPTO" and cfg["bybit"]) else fetch_yfinance_ohlcv(cfg["yf"], "15m", "2d")
        if not df_15m.empty:
            decimals = get_decimals(float(sig["entry"]))
            # Append newer candles to signal's visual chart window so user sees post-signal movement
            if isinstance(sig.get("candles"), list) and sig["candles"]:
                existing_map = {c["t"]: c for c in sig["candles"]}
                for ts, r in df_15m.iloc[-40:].iterrows():
                    t_sec = int(ts.timestamp())
                    if t_sec >= sig["candles"][0]["t"]:
                        existing_map[t_sec] = {
                            "t": t_sec,
                            "o": round(float(r["Open"]), decimals),
                            "h": round(float(r["High"]), decimals),
                            "l": round(float(r["Low"]), decimals),
                            "c": round(float(r["Close"]), decimals),
                        }
                sig["candles"] = [existing_map[k] for k in sorted(existing_map.keys())][-70:]

            if created_dt is not None:
                df_check = df_15m[df_15m.index >= (created_dt - timedelta(minutes=15))]
            else:
                df_check = df_15m.iloc[-4:]

            direction = sig.get("type")
            sl = float(sig["sl"])
            tp1 = float(sig["tp1"])
            tp2 = float(sig["tp2"])

            for ts, row in df_check.iterrows():
                hi = float(row["High"])
                lo = float(row["Low"])
                hit_time = ts.strftime("%Y-%m-%d %H:%M UTC")

                if direction == "BUY":
                    if lo <= sl:
                        sig["status"] = "STOP LOSS HIT"
                        sig["exit_time"] = hit_time
                        sig["r_multiple"] = -1.0
                        send_telegram_update(f"🛑 <b>STOP LOSS HIT — {pair} BUY</b> (-1.0R)")
                        break
                    elif hi >= tp2:
                        sig["status"] = "TP2 HIT"
                        sig["exit_time"] = hit_time
                        sig["r_multiple"] = 3.0
                        send_telegram_update(f"🚀 <b>TP2 HIT — {pair} BUY</b> (+3.0R)")
                        break
                    elif hi >= tp1:
                        sig["status"] = "TP1 HIT"
                        sig["exit_time"] = hit_time
                        sig["r_multiple"] = 2.0
                        send_telegram_update(f"✅ <b>TP1 HIT (1:2 R:R) — {pair} BUY</b> (+2.0R)")
                        break
                elif direction == "SELL":
                    if hi >= sl:
                        sig["status"] = "STOP LOSS HIT"
                        sig["exit_time"] = hit_time
                        sig["r_multiple"] = -1.0
                        send_telegram_update(f"🛑 <b>STOP LOSS HIT — {pair} SELL</b> (-1.0R)")
                        break
                    elif lo <= tp2:
                        sig["status"] = "TP2 HIT"
                        sig["exit_time"] = hit_time
                        sig["r_multiple"] = 3.0
                        send_telegram_update(f"🚀 <b>TP2 HIT — {pair} SELL</b> (+3.0R)")
                        break
                    elif lo <= tp1:
                        sig["status"] = "TP1 HIT"
                        sig["exit_time"] = hit_time
                        sig["r_multiple"] = 2.0
                        send_telegram_update(f"✅ <b>TP1 HIT (1:2 R:R) — {pair} SELL</b> (+2.0R)")
                        break

        if sig.get("status") == "ACTIVE" and sig.get("expires_at"):
            try:
                exp_dt = datetime.strptime(sig["expires_at"], "%Y-%m-%d %H:%M UTC").replace(tzinfo=timezone.utc)
                if now_utc >= exp_dt:
                    sig["status"] = "EXPIRED"
                    sig["exit_time"] = now_str
                    sig["r_multiple"] = 0.0
            except Exception:
                pass

    return signals


def compute_performance_stats(signals: list) -> dict:
    closed = [s for s in signals if s.get("status") in ("TP1 HIT", "TP2 HIT", "SL HIT", "STOP LOSS HIT")]

    def calc_bucket(items: list) -> dict:
        if not items:
            return {
                "closed_trades": 0,
                "win_rate": 0.0,
                "profit_factor": 0.0,
                "avg_r": 0.0,
                "expectancy": 0.0,
                "max_drawdown_r": 0.0,
                "max_consec_wins": 0,
                "max_consec_losses": 0,
            }
        wins = 0
        gross_win_r = 0.0
        gross_loss_r = 0.0
        equity = peak = max_dd = 0.0
        cw = cl = max_cw = max_cl = 0

        for s in reversed(items):
            st = s.get("status", "")
            r_val = float(s.get("r_multiple", 2.0 if "TP1" in st else (3.0 if "TP2" in st else -1.0)))
            if r_val > 0:
                wins += 1
                gross_win_r += r_val
                cw += 1
                cl = 0
                max_cw = max(max_cw, cw)
            else:
                gross_loss_r += abs(r_val)
                cl += 1
                cw = 0
                max_cl = max(max_cl, cl)
            equity += r_val
            peak = max(peak, equity)
            max_dd = max(max_dd, peak - equity)

        total = len(items)
        pf = round(gross_win_r / gross_loss_r, 2) if gross_loss_r > 0 else round(gross_win_r, 2)
        avg_r = round((gross_win_r - gross_loss_r) / total, 2)
        return {
            "closed_trades": total,
            "win_rate": round((wins / total) * 100, 1),
            "profit_factor": pf,
            "avg_r": avg_r,
            "expectancy": avg_r,
            "max_drawdown_r": round(max_dd, 2),
            "max_consec_wins": max_cw,
            "max_consec_losses": max_cl,
        }

    by_strategy = {}
    by_pair = {}
    by_regime = {}
    for s in closed:
        by_strategy.setdefault(s.get("strategy", "Unknown"), []).append(s)
        by_pair.setdefault(s.get("pair", "Unknown"), []).append(s)
        by_regime.setdefault(s.get("regime", "Unknown"), []).append(s)

    overall = calc_bucket(closed)
    overall["by_strategy"] = {k: calc_bucket(v) for k, v in by_strategy.items()}
    overall["by_pair"] = {k: calc_bucket(v) for k, v in by_pair.items()}
    overall["by_regime"] = {k: calc_bucket(v) for k, v in by_regime.items()}
    return overall


# ==========================================
# MAIN SCANNER ORCHESTRATOR
# ==========================================
def main():
    db = load_database()
    signals = update_signal_lifecycles(db["signals"])

    btc_1h = fetch_bybit_ohlcv("BTCUSDT", "60", 60)
    if btc_1h.empty:
        btc_1h = fetch_yfinance_ohlcv("BTC-USD", "1h", "7d")
    btc_bias = "BUY" if (not btc_1h.empty and float(btc_1h["Close"].iloc[-1]) > float(btc_1h["Close"].iloc[-12])) else "SELL"

    fx_returns = {}
    for p, c in PAIRS.items():
        if c["cat"] == "FOREX":
            df_tmp = fetch_yfinance_ohlcv(c["yf"], "1h", "3d")
            if len(df_tmp) >= 6:
                fx_returns[p] = (float(df_tmp["Close"].iloc[-1]) - float(df_tmp["Close"].iloc[-6])) / float(df_tmp["Close"].iloc[-6]) * 100
    currency_strength = compute_currency_strength(fx_returns)

    active_signals = [s for s in signals if s.get("status") == "ACTIVE"]
    active_pairs = {s.get("pair") for s in active_signals}
    market_scan = []
    new_signals = 0

    for pair, cfg in PAIRS.items():
        if pair in active_pairs:
            market_scan.append({
                "pair": pair,
                "category": cfg["cat"],
                "decision": "ACTIVE",
                "regime": "Active Trade",
                "strategy": "Managing Open Position",
                "score": 85,
                "wait_reason": "Position currently active on dashboard",
            })
            continue

        exp_ok, exp_reason = check_exposure_allowed(pair, cfg["cat"], active_signals)
        if not exp_ok:
            market_scan.append({
                "pair": pair,
                "category": cfg["cat"],
                "decision": "WAIT",
                "regime": "Risk Guard",
                "strategy": "Exposure Filter",
                "score": 0,
                "wait_reason": exp_reason,
            })
            continue

        result = evaluate_pair(pair, cfg, btc_bias, currency_strength)

        if result["decision"] in ("BUY", "SELL"):
            if new_signals >= MAX_NEW_SIGNALS_PER_RUN:
                market_scan.append({
                    "pair": pair,
                    "category": cfg["cat"],
                    "decision": "WAIT",
                    "regime": result["regime"],
                    "strategy": result["strategy"],
                    "score": result["score"],
                    "wait_reason": "Cycle cap reached — queued for next 15m scan",
                })
                continue

            approved, adj_score, ai_note = verify_with_groq(result)
            if not approved:
                market_scan.append({
                    "pair": pair,
                    "category": cfg["cat"],
                    "decision": "WAIT",
                    "regime": result["regime"],
                    "strategy": result["strategy"],
                    "score": adj_score,
                    "wait_reason": f"AI Risk Filter Hold: {ai_note}",
                })
                continue

            result["score"] = adj_score
            result["confidence"] = adj_score
            result["ai_verdict"] = ai_note

            clean_sig = {k: v for k, v in result.items() if k != "sparkline"}
            signals.insert(0, clean_sig)
            active_signals.append(clean_sig)
            send_telegram_signal(result)
            new_signals += 1

            market_scan.append({
                "pair": pair,
                "category": cfg["cat"],
                "decision": result["decision"],
                "regime": result["regime"],
                "strategy": result["strategy"],
                "score": adj_score,
                "wait_reason": result["reason"],
            })
            time.sleep(2)
        else:
            market_scan.append({
                "pair": pair,
                "category": cfg["cat"],
                "decision": "WAIT",
                "regime": result.get("regime", "Scanning"),
                "strategy": result.get("strategy", "None"),
                "score": result.get("score", 0),
                "wait_reason": result.get("wait_reason", "Awaiting valid setup"),
            })

    # Keep candle arrays on top 40 signals to keep signals.json fast and lightweight
    trimmed_signals = []
    for idx, s in enumerate(signals[:500]):
        if idx >= 40 and "candles" in s:
            s = {k: v for k, v in s.items() if k != "candles"}
        trimmed_signals.append(s)

    now_utc_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    out_db = {
        "updated_at": now_utc_str,
        "btc_bias": btc_bias,
        "currency_strength": currency_strength,
        "performance": compute_performance_stats(trimmed_signals),
        "market_scan": market_scan,
        "signals": trimmed_signals,
    }

    with open(SIGNALS_FILE, "w", encoding="utf-8") as f:
        json.dump(out_db, f, indent=2)

    print(f"Scan complete ({now_utc_str}) | New Actionable Signals: {new_signals} | Active Open: {len(active_signals)}")


if __name__ == "__main__":
    main()
