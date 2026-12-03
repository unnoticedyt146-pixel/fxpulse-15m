import math
import pandas as pd

# ==========================================
# V1.0 EXPERIMENTAL STRATEGY PARAMETERS
# ==========================================
ENGINE_VERSION = "V1.0-Audit"
EXIT_ENGINE_VERSION = "V1.1-ExitGuard"
MAX_ENTRY_EXTENSION_ATR = 1.0   # Max distance from EMA20 or Active FVG Zone
PULLBACK_WINDOW_CANDLES = 6     # Max closed 15M candles after BOS to wait for pullback
MIN_BOS_DISPLACEMENT_ATR = 0.55 # Minimum body-close breakout beyond swing level
MIN_RR_RATIO = 1.95             # Minimum 1:2 R:R threshold
MIN_CONFLUENCE_SCORE = 70       # Minimum 70/100 score threshold

# V1.1 Lifecycle Constants
UNFILLED_EXPIRY_HOURS = 4
ACTIVE_HORIZON_HOURS = 24
BAR_MINUTES_15M = 15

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
# REALISTIC EXECUTION FRICTION MODEL
# ==========================================
def get_execution_friction(pair: str, cat: str, ref_price: float) -> dict:
    """
    Returns realistic half-spread, slippage, and round-trip commission cost
    in price units for both Live Execution reference and Backtest simulation.
    """
    if cat == "CRYPTO":
        half_spread = ref_price * 0.00025   # 0.025% half-spread (0.05% full)
        slippage = ref_price * 0.00020      # 0.02% slippage
        comm_rt = ref_price * 0.00080       # 0.08% round-trip taker fee
        label = "0.05% Spread + 0.04% Slip + 0.08% Comm"
    elif pair in ("XAU/USD", "XAG/USD"):
        half_spread = 0.18 if pair == "XAU/USD" else 0.015
        slippage = 0.12 if pair == "XAU/USD" else 0.010
        comm_rt = 0.07 if pair == "XAU/USD" else 0.005
        label = "$0.36 Spread + $0.24 Slip + $0.07 Comm"
    elif cat == "METALS_INDICES":
        half_spread = 1.25
        slippage = 0.85
        comm_rt = 0.40
        label = "2.5pt Spread + 1.7pt Slip + 0.4pt Comm"
    else:
        pip = 0.01 if "JPY" in pair else 0.0001
        half_spread = 0.6 * pip             # 1.2 pips full spread
        slippage = 0.4 * pip                # 0.4 pip slippage
        comm_rt = 0.5 * pip                 # 0.5 pip equivalent commission
        label = "1.2p Spread + 0.8p Slip + 0.5p Comm"

    return {
        "half_spread": half_spread,
        "slippage": slippage,
        "comm_rt": comm_rt,
        "total_entry_cost": half_spread + slippage,
        "label": label,
    }


def get_decimals(price: float) -> int:
    if price >= 1000:
        return 2
    if price >= 10:
        return 3
    if price >= 1:
        return 4
    return 5


# ==========================================
# STRICT CLOSED-CANDLE FILTERING
# ==========================================
def get_closed_candles(df: pd.DataFrame, now_utc: pd.Timestamp, bar_minutes: int) -> pd.DataFrame:
    """
    Strictly drops any in-progress (unclosed) candle.
    A candle stamped at timestamp T with duration `bar_minutes` is closed iff T + bar_minutes <= now_utc.
    """
    if df is None or df.empty:
        return pd.DataFrame()
    bar_delta = pd.Timedelta(minutes=bar_minutes)
    return df[(df.index + bar_delta) <= now_utc].copy()


# ==========================================
# TECHNICAL INDICATORS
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
    return df


# ==========================================
# SESSION & CURRENCY STRENGTH
# ==========================================
def get_forex_session_context(cat: str, now_utc: pd.Timestamp) -> tuple[str, bool, str]:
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


# ==========================================
# ACTIVE, UNMITIGATED FVG DETECTOR
# ==========================================
def find_active_fvg(df_15m: pd.DataFrame, direction: str, lookback: int = 12) -> dict | None:
    """
    Validates Condition 2: FVG must exist, remain unmitigated (not completely filled
    by subsequent candles), and sit on the proper discount/premium side of price.
    df_15m contains ONLY closed candles up to trigger candle (-1).
    """
    n = len(df_15m)
    if n < lookback + 4:
        return None
    curr_close = float(df_15m["Close"].iloc[-1])

    # Search backwards from most recent completed 3-candle impulse
    for i in range(n - 2, n - lookback, -1):
        c1 = df_15m.iloc[i - 2]
        c3 = df_15m.iloc[i]

        if direction == "BUY":
            gap_low = float(c1["High"])
            gap_high = float(c3["Low"])
            if gap_high > gap_low:
                # Check subsequent candles after i: did any candle close completely below gap_low?
                subsequent = df_15m.iloc[i + 1:]
                invalidated = any(float(r["Close"]) < gap_low for _, r in subsequent.iterrows())
                if not invalidated and curr_close >= gap_low:
                    return {"low": gap_low, "high": gap_high, "mid": (gap_low + gap_high) / 2.0}
        else:
            gap_high = float(c1["Low"])
            gap_low = float(c3["High"])
            if gap_high > gap_low:
                subsequent = df_15m.iloc[i + 1:]
                invalidated = any(float(r["Close"]) > gap_high for _, r in subsequent.iterrows())
                if not invalidated and curr_close <= gap_high:
                    return {"low": gap_low, "high": gap_high, "mid": (gap_low + gap_high) / 2.0}
    return None


# ==========================================
# STRICT BODY-CLOSE BOS & PULLBACK WINDOW
# ==========================================
def detect_bos_with_pullback(df_15m: pd.DataFrame, direction: str, atr: float) -> dict | None:
    """
    Enforces:
    1. Body close beyond prior swing high/low by at least MIN_BOS_DISPLACEMENT_ATR * ATR.
    2. BOS must have occurred within the last `PULLBACK_WINDOW_CANDLES` (6 closed candles).
       If 0 bars ago (just broke out), returns None -> NO CHASING (wait for pullback).
    """
    n = len(df_15m)
    if n < 30:
        return None

    # Look back 1 to PULLBACK_WINDOW_CANDLES bars for the BOS candle
    for bars_ago in range(1, PULLBACK_WINDOW_CANDLES + 1):
        bos_idx = n - 1 - bars_ago
        if bos_idx < 18:
            break
        bos_candle = df_15m.iloc[bos_idx]
        bos_close = float(bos_candle["Close"])
        bos_open = float(bos_candle["Open"])

        if direction == "BUY":
            prior_swing_hi = float(df_15m["High"].iloc[bos_idx - 15:bos_idx].max())
            if bos_close > prior_swing_hi + (MIN_BOS_DISPLACEMENT_ATR * atr) and bos_close > bos_open:
                # Ensure structure has not broken downwards since BOS
                post_low = float(df_15m["Low"].iloc[bos_idx:].min())
                prior_swing_lo = float(df_15m["Low"].iloc[bos_idx - 12:bos_idx + 1].min())
                if post_low > prior_swing_lo:
                    return {
                        "bos_level": prior_swing_hi,
                        "bars_ago": bars_ago,
                        "swing_low": prior_swing_lo,
                    }
        else:
            prior_swing_lo = float(df_15m["Low"].iloc[bos_idx - 15:bos_idx].min())
            if bos_close < prior_swing_lo - (MIN_BOS_DISPLACEMENT_ATR * atr) and bos_close < bos_open:
                post_high = float(df_15m["High"].iloc[bos_idx:].max())
                prior_swing_hi = float(df_15m["High"].iloc[bos_idx - 12:bos_idx + 1].max())
                if post_high < prior_swing_hi:
                    return {
                        "bos_level": prior_swing_lo,
                        "bars_ago": bars_ago,
                        "swing_high": prior_swing_hi,
                    }
    return None


# ==========================================
# MARKET REGIME DETECTOR (CLOSED CANDLES)
# ==========================================
def detect_market_regime(df_15m: pd.DataFrame) -> dict:
    c = df_15m.iloc[-1]  # Strictly last CLOSED 15M candle
    adx = float(c["ADX"]) if not math.isnan(c["ADX"]) else 18.0
    atr = float(c["ATR"])
    atr_ma = float(c["ATR_MA50"]) if not math.isnan(c["ATR_MA50"]) and c["ATR_MA50"] > 0 else atr
    atr_ratio = atr / atr_ma if atr_ma > 0 else 1.0

    bb_w = float(c["BB_WIDTH"]) if not math.isnan(c["BB_WIDTH"]) else 0.01
    bb_w_prev = float(df_15m["BB_WIDTH"].iloc[-11:-1].mean()) if len(df_15m) > 15 else bb_w

    close = float(c["Close"])
    ema20 = float(c["EMA20"])
    ema50 = float(c["EMA50"])

    box_high = float(df_15m["High"].iloc[-21:-1].max())
    box_low = float(df_15m["Low"].iloc[-21:-1].min())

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
# UNIFIED EVALUATION ENGINE (LIVE & BACKTEST)
# ==========================================
def evaluate_market_snapshot(
    pair: str,
    cfg: dict,
    df_1h_raw: pd.DataFrame,
    df_15m_raw: pd.DataFrame,
    now_utc: pd.Timestamp,
    btc_bias: str = "BUY",
    currency_strength: dict | None = None,
    data_source: str = "Feed",
) -> dict:
    """
    Pure, deterministic, zero-lookahead evaluation function shared identically
    by both `bot.py` (Live) and `backtest.py` (Walk-Forward OOS).
    """
    currency_strength = currency_strength or {}
    now_str = now_utc.strftime("%Y-%m-%d %H:%M UTC")
    session_name, session_ok, session_note = get_forex_session_context(cfg["cat"], now_utc)

    # 1. Enforce strictly closed candles across 15M, 1H, and 4H
    df_15m = get_closed_candles(df_15m_raw, now_utc, 15)
    df_1h = get_closed_candles(df_1h_raw, now_utc, 60)

    if len(df_1h) < 80 or len(df_15m) < 80:
        return {
            "pair": pair,
            "decision": "WAIT",
            "regime": "DATA_UNAVAILABLE",
            "strategy": "None",
            "score": 0,
            "wait_reason": "Insufficient closed historical candles",
            "data_source": data_source,
            "updated_at": now_str,
        }

    # Resample 1H into 4H and drop any incomplete 4H candle (Condition A)
    df_4h_all = df_1h.resample("4h").agg({
        "Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"
    }).dropna()
    df_4h = get_closed_candles(df_4h_all, now_utc, 240)

    if len(df_4h) < 10:
        return {
            "pair": pair,
            "decision": "WAIT",
            "regime": "DATA_UNAVAILABLE",
            "strategy": "None",
            "score": 0,
            "wait_reason": "Insufficient closed 4H candles for macro bias",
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
    df_4h = compute_indicators(df_4h)

    regime_info = detect_market_regime(df_15m)
    route = regime_info["strategy_route"]

    # Trigger candle is strictly the last CLOSED 15M candle (-1)
    trigger_ts = df_15m.index[-1]
    c_trig = df_15m.iloc[-1]
    c_prev = df_15m.iloc[-2]

    # Condition 1: Entry reference = Close of last closed 15M candle + realistic friction
    ref_close = float(c_trig["Close"])
    atr = float(c_trig["ATR"])
    if atr <= 0 or math.isnan(atr):
        return {
            "pair": pair,
            "decision": "WAIT",
            "regime": regime_info["label"],
            "strategy": "None",
            "score": 0,
            "wait_reason": "Closed-candle ATR unavailable",
            "data_source": data_source,
            "updated_at": now_str,
        }

    decimals = get_decimals(ref_close)
    friction = get_execution_friction(pair, cfg["cat"], ref_close)

    # Macro biases from strictly CLOSED 4H, 1H, and 15M candles
    bias_4h = "BUY" if float(df_4h["Close"].iloc[-1]) > float(df_4h["EMA20"].iloc[-1]) else "SELL"
    bias_1h = "BUY" if float(df_1h["Close"].iloc[-1]) > float(df_1h["EMA50"].iloc[-1]) else "SELL"
    bias_15m = "BUY" if ref_close > float(c_trig["EMA50"]) else "SELL"

    if route == "WAIT":
        return {
            "pair": pair,
            "decision": "WAIT",
            "regime": regime_info["label"],
            "strategy": "No Strategy (Regime Filter)",
            "score": 35,
            "wait_reason": f"{regime_info['label']} (ADX {regime_info['adx']}, ATR {regime_info['atr_ratio']}x) — awaiting clear regime",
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
    raw_sl = 0.0
    raw_tp1 = 0.0
    raw_tp2 = 0.0
    invalidation_reason = ""
    zone_anchor = float(c_trig["EMA20"])
    zone_label = "EMA20"

    rsi = float(c_trig["RSI"])
    macd_hist = float(c_trig["MACD_HIST"])
    macd_prev = float(c_prev["MACD_HIST"])
    ema20 = float(c_trig["EMA20"])

    # ==========================================================
    # STRATEGY A: TREND CONTINUATION (STRICT BOS + PULLBACK)
    # ==========================================================
    if route == "TREND_CONTINUATION":
        strategy_name = "Strategy A: Trend Continuation"
        cand_dir = "BUY" if (bias_1h == "BUY" and bias_15m == "BUY") else ("SELL" if (bias_1h == "SELL" and bias_15m == "SELL") else None)
        if not cand_dir:
            return {
                "pair": pair,
                "decision": "WAIT",
                "regime": regime_info["label"],
                "strategy": strategy_name,
                "score": 44,
                "wait_reason": "1H & 15M EMA alignment conflicted",
                "data_source": data_source,
                "updated_at": now_str,
            }

        bos_info = detect_bos_with_pullback(df_15m, cand_dir, atr)
        if not bos_info:
            return {
                "pair": pair,
                "decision": "WAIT",
                "regime": regime_info["label"],
                "strategy": strategy_name,
                "score": 52,
                "wait_reason": f"No valid body-close BOS within {PULLBACK_WINDOW_CANDLES}-bar pullback window (no chasing)",
                "data_source": data_source,
                "updated_at": now_str,
            }

        active_fvg = find_active_fvg(df_15m, cand_dir)
        in_ema_zone = abs(ref_close - ema20) <= (MAX_ENTRY_EXTENSION_ATR * atr)
        in_fvg_zone = False
        if active_fvg:
            in_fvg_zone = (active_fvg["low"] - 0.35 * atr) <= ref_close <= (active_fvg["high"] + 0.35 * atr)
            zone_anchor = active_fvg["mid"]
            zone_label = f"Active FVG ({round(active_fvg['low'], decimals)}-{round(active_fvg['high'], decimals)})"
        else:
            zone_anchor = ema20
            zone_label = f"EMA20 ({round(ema20, decimals)})"

        if not (in_ema_zone or in_fvg_zone):
            ext_atr = round(abs(ref_close - zone_anchor) / atr, 2)
            return {
                "pair": pair,
                "decision": "WAIT",
                "regime": regime_info["label"],
                "strategy": strategy_name,
                "score": 58,
                "wait_reason": f"Entry extended {ext_atr}x ATR from {zone_label} (> {MAX_ENTRY_EXTENSION_ATR}x ATR limit)",
                "data_source": data_source,
                "updated_at": now_str,
            }

        direction = cand_dir
        pts_structure = 18
        pts_bos = 15
        confirmations.append(f"Body-Close {direction} BOS ({bos_info['bars_ago']} bars ago) + Pullback")

        if bias_4h == direction:
            pts_trend = 15
            confirmations.append("Closed 4H & 1H Macro Trend Aligned")
        else:
            pts_trend = 6
            conflicts.append("Closed 4H Candle Counter-Trend")

        if in_fvg_zone:
            pts_zone = 10
            confirmations.append(f"Pullback into Unmitigated {zone_label}")
        else:
            pts_zone = 9
            confirmations.append(f"Pullback into {zone_label} Discount/Premium Zone")

        if direction == "BUY":
            swing_lo = bos_info["swing_low"]
            pts_liquidity = 11 if swing_lo <= float(df_15m["Low"].iloc[-28:-14].min()) + 0.3 * atr else 7
            if pts_liquidity >= 11:
                confirmations.append("Internal Liquidity Swept on Pullback")
            if 42 <= rsi <= 66 and macd_hist >= macd_prev:
                pts_momentum = 10
                confirmations.append(f"RSI ({round(rsi,1)}) & MACD Resuming Upward")
            else:
                pts_momentum = 4
                conflicts.append("Momentum confirmation still mild")

            raw_sl = min(swing_lo - 0.45 * atr, ref_close - 1.4 * atr)
            risk = ref_close - raw_sl
            raw_tp1 = ref_close + 2.0 * risk
            raw_tp2 = max(float(df_1h["High"].iloc[-24:].max()), ref_close + 3.0 * risk)
            invalidation_reason = f"15M candle close below HL ({round(raw_sl, decimals)})"
        else:
            swing_hi = bos_info["swing_high"]
            pts_liquidity = 11 if swing_hi >= float(df_15m["High"].iloc[-28:-14].max()) - 0.3 * atr else 7
            if pts_liquidity >= 11:
                confirmations.append("Internal Buy-Side Liquidity Swept")
            if 34 <= rsi <= 58 and macd_hist <= macd_prev:
                pts_momentum = 10
                confirmations.append(f"RSI ({round(rsi,1)}) & MACD Resuming Downward")
            else:
                pts_momentum = 4
                conflicts.append("Downward momentum confirmation mild")

            raw_sl = max(swing_hi + 0.45 * atr, ref_close + 1.4 * atr)
            risk = raw_sl - ref_close
            raw_tp1 = ref_close - 2.0 * risk
            raw_tp2 = min(float(df_1h["Low"].iloc[-24:].min()), ref_close - 3.0 * risk)
            invalidation_reason = f"15M candle close above LH ({round(raw_sl, decimals)})"

    # ==========================================================
    # STRATEGY B: TRUE LIQUIDITY SWEEP + CHoCH REVERSAL
    # ==========================================================
    elif route == "LIQUIDITY_REVERSAL":
        strategy_name = "Strategy B: Liquidity Reversal"
        prior_low = float(df_15m["Low"].iloc[-36:-6].min())
        prior_high = float(df_15m["High"].iloc[-36:-6].max())
        sweep_window = df_15m.iloc[-5:]
        recent_low = float(sweep_window["Low"].min())
        recent_high = float(sweep_window["High"].max())

        # True Bullish Sweep: Low strictly broke below prior_low AND trigger candle closed back above prior_low
        bull_sweep = (recent_low < prior_low) and (ref_close > prior_low) and (ref_close > float(c_trig["Open"]))
        # True Bearish Sweep: High strictly broke above prior_high AND trigger candle closed back below prior_high
        bear_sweep = (recent_high > prior_high) and (ref_close < prior_high) and (ref_close < float(c_trig["Open"]))

        if bull_sweep:
            local_hi = float(df_15m["High"].iloc[-6:-1].max())
            if ref_close <= local_hi:
                return {
                    "pair": pair,
                    "decision": "WAIT",
                    "regime": regime_info["label"],
                    "strategy": strategy_name,
                    "score": 56,
                    "wait_reason": f"Liquidity swept below {round(prior_low, decimals)}, awaiting body-close CHoCH above {round(local_hi, decimals)}",
                    "data_source": data_source,
                    "updated_at": now_str,
                }
            direction = "BUY"
            pts_liquidity = 15
            pts_bos = 14
            pts_structure = 16
            confirmations.append(f"True Sell-Side Sweep (< {round(prior_low, decimals)}) + Body-Close CHoCH")
            pts_trend = 12 if bias_1h == "BUY" else 6
            if bias_1h != "BUY":
                conflicts.append("Counter to 1H EMA50 slope (Reversal setup)")

            active_fvg = find_active_fvg(df_15m, "BUY")
            zone_anchor = active_fvg["mid"] if active_fvg else ema20
            pts_zone = 9 if active_fvg else 7
            if active_fvg:
                confirmations.append("Displacement formed Active Bullish FVG")

            if rsi <= 48 and macd_hist > macd_prev:
                pts_momentum = 10
                confirmations.append(f"Reversal Momentum Confirmed (RSI {round(rsi,1)})")
            else:
                pts_momentum = 5

            raw_sl = min(recent_low - 0.45 * atr, ref_close - 1.4 * atr)
            risk = ref_close - raw_sl
            raw_tp1 = ref_close + 2.0 * risk
            raw_tp2 = max(prior_high, ref_close + 3.0 * risk)
            invalidation_reason = f"Close below sweep wick low ({round(raw_sl, decimals)})"

        elif bear_sweep:
            local_lo = float(df_15m["Low"].iloc[-6:-1].min())
            if ref_close >= local_lo:
                return {
                    "pair": pair,
                    "decision": "WAIT",
                    "regime": regime_info["label"],
                    "strategy": strategy_name,
                    "score": 56,
                    "wait_reason": f"Liquidity swept above {round(prior_high, decimals)}, awaiting body-close CHoCH below {round(local_lo, decimals)}",
                    "data_source": data_source,
                    "updated_at": now_str,
                }
            direction = "SELL"
            pts_liquidity = 15
            pts_bos = 14
            pts_structure = 16
            confirmations.append(f"True Buy-Side Sweep (> {round(prior_high, decimals)}) + Body-Close CHoCH")
            pts_trend = 12 if bias_1h == "SELL" else 6
            if bias_1h != "SELL":
                conflicts.append("Counter to 1H EMA50 slope (Reversal setup)")

            active_fvg = find_active_fvg(df_15m, "SELL")
            zone_anchor = active_fvg["mid"] if active_fvg else ema20
            pts_zone = 9 if active_fvg else 7
            if active_fvg:
                confirmations.append("Displacement formed Active Bearish FVG")

            if rsi >= 52 and macd_hist < macd_prev:
                pts_momentum = 10
                confirmations.append(f"Reversal Momentum Confirmed (RSI {round(rsi,1)})")
            else:
                pts_momentum = 5

            raw_sl = max(recent_high + 0.45 * atr, ref_close + 1.4 * atr)
            risk = raw_sl - ref_close
            raw_tp1 = ref_close - 2.0 * risk
            raw_tp2 = min(prior_low, ref_close - 3.0 * risk)
            invalidation_reason = f"Close above sweep wick high ({round(raw_sl, decimals)})"

    # ==========================================================
    # STRATEGY C: RANGE BREAKOUT + RETEST (NO CHASING)
    # ==========================================================
    elif route == "RANGE_BREAKOUT":
        strategy_name = "Strategy C: Range Breakout"
        # Require breakout to have occurred 1-4 closed candles ago and now retesting box boundary
        for bars_ago in range(1, 5):
            b_idx = len(df_15m) - 1 - bars_ago
            if b_idx < 25:
                break
            box_high = float(df_15m["High"].iloc[b_idx - 20:b_idx].max())
            box_low = float(df_15m["Low"].iloc[b_idx - 20:b_idx].min())
            b_close = float(df_15m["Close"].iloc[b_idx])
            b_open = float(df_15m["Open"].iloc[b_idx])
            b_body = abs(b_close - b_open)
            b_range = max(float(df_15m["High"].iloc[b_idx] - df_15m["Low"].iloc[b_idx]), 1e-9)

            if b_close > box_high + (0.4 * atr) and (b_body / b_range) >= 0.55:
                if ref_close > box_high and abs(ref_close - box_high) <= (MAX_ENTRY_EXTENSION_ATR * atr):
                    direction = "BUY"
                    zone_anchor = box_high
                    pts_bos = 15
                    pts_structure = 17
                    pts_zone = 10
                    confirmations.append(f"Breakout & Retest Holding above Box High ({round(box_high, decimals)})")
                    pts_trend = 14 if bias_1h == "BUY" else 7
                    pts_liquidity = 11
                    pts_momentum = 10 if rsi < 72 and macd_hist >= macd_prev else 5
                    raw_sl = min(box_high - 0.65 * atr, ref_close - 1.4 * atr)
                    risk = ref_close - raw_sl
                    raw_tp1 = ref_close + 2.0 * risk
                    raw_tp2 = ref_close + 3.0 * risk
                    invalidation_reason = f"Failed breakout — close back below {round(box_high, decimals)}"
                    break

            elif b_close < box_low - (0.4 * atr) and (b_body / b_range) >= 0.55:
                if ref_close < box_low and abs(box_low - ref_close) <= (MAX_ENTRY_EXTENSION_ATR * atr):
                    direction = "SELL"
                    zone_anchor = box_low
                    pts_bos = 15
                    pts_structure = 17
                    pts_zone = 10
                    confirmations.append(f"Breakdown & Retest Holding below Box Low ({round(box_low, decimals)})")
                    pts_trend = 14 if bias_1h == "SELL" else 7
                    pts_liquidity = 11
                    pts_momentum = 10 if rsi > 28 and macd_hist <= macd_prev else 5
                    raw_sl = max(box_low + 0.65 * atr, ref_close + 1.4 * atr)
                    risk = raw_sl - ref_close
                    raw_tp1 = ref_close - 2.0 * risk
                    raw_tp2 = ref_close - 3.0 * risk
                    invalidation_reason = f"Failed breakdown — close back above {round(box_low, decimals)}"
                    break

    if not direction:
        return {
            "pair": pair,
            "decision": "WAIT",
            "regime": regime_info["label"],
            "strategy": strategy_name or "Regime Scanner",
            "score": 46,
            "wait_reason": f"In {regime_info['label']}, awaiting closed-candle sweep/retest within {MAX_ENTRY_EXTENSION_ATR}x ATR",
            "data_source": data_source,
            "updated_at": now_str,
        }

    # Condition 1 & B: Final Entry Extension Check using closed-candle ATR
    entry_ext_atr = round(abs(ref_close - zone_anchor) / atr, 2)
    if entry_ext_atr > MAX_ENTRY_EXTENSION_ATR:
        return {
            "pair": pair,
            "decision": "WAIT",
            "regime": regime_info["label"],
            "strategy": strategy_name,
            "score": 55,
            "wait_reason": f"Rejected: Entry extension {entry_ext_atr}x ATR exceeds {MAX_ENTRY_EXTENSION_ATR}x ATR limit",
            "data_source": data_source,
            "updated_at": now_str,
        }

    # Volume / Flow (10 pts) & Context (5 pts)
    if cfg["cat"] == "CRYPTO":
        vol_now = float(c_trig["Volume"])
        vol_avg = float(df_15m["Volume"].iloc[-21:-1].mean())
        pts_volume = 9 if (vol_avg > 0 and vol_now >= vol_avg) else 5
        if pts_volume == 9:
            confirmations.append("Above-Average Closed-Candle Volume")
        if pair != "BTC/USD":
            if btc_bias == direction:
                pts_context = 5
                confirmations.append(f"Aligned with Closed BTC Bias ({btc_bias})")
            else:
                pts_context = 1
                conflicts.append(f"Diverges from BTC Bias ({btc_bias})")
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
        pts_context = 5 if bias_4h == direction else 2
        confirmations.append(f"{session_name} Institutional Flow")

    total_score = min(100, pts_structure + pts_trend + pts_liquidity + pts_bos + pts_zone + pts_momentum + pts_volume + pts_context)

    # Apply realistic Bid/Ask Spread + Slippage adjustment to Entry
    cost = friction["total_entry_cost"]
    if direction == "BUY":
        exec_entry = round(ref_close + cost, decimals)
        sl = round(raw_sl, decimals)
        sl_dist = exec_entry - sl
        tp1 = round(exec_entry + 2.0 * sl_dist, decimals)
        tp2 = round(max(raw_tp2, exec_entry + 3.0 * sl_dist), decimals)
    else:
        exec_entry = round(ref_close - cost, decimals)
        sl = round(raw_sl, decimals)
        sl_dist = sl - exec_entry
        tp1 = round(exec_entry - 2.0 * sl_dist, decimals)
        tp2 = round(min(raw_tp2, exec_entry - 3.0 * sl_dist), decimals)

    if sl_dist <= 0:
        return {
            "pair": pair,
            "decision": "WAIT",
            "regime": regime_info["label"],
            "strategy": strategy_name,
            "score": total_score,
            "wait_reason": "Spread/slippage eroded stop buffer",
            "data_source": data_source,
            "updated_at": now_str,
        }

    rr_val = round(abs(tp1 - exec_entry) / sl_dist, 2)
    if rr_val < MIN_RR_RATIO:
        return {
            "pair": pair,
            "decision": "WAIT",
            "regime": regime_info["label"],
            "strategy": strategy_name,
            "score": total_score,
            "wait_reason": f"Net R:R after spread/slippage ({rr_val}:1) < 2.0:1",
            "data_source": data_source,
            "updated_at": now_str,
        }

    if total_score < MIN_CONFLUENCE_SCORE:
        return {
            "pair": pair,
            "decision": "WAIT",
            "regime": regime_info["label"],
            "strategy": strategy_name,
            "score": total_score,
            "wait_reason": f"Score {total_score}/100 below {MIN_CONFLUENCE_SCORE} threshold ({', '.join(conflicts) if conflicts else 'insufficient confluence'})",
            "data_source": data_source,
            "updated_at": now_str,
        }

    # Build last 15 closed candles OHLC for Skeptical AI Auditor & Chart Modal
    recent_15_ohlc = [
        {
            "time": ts.strftime("%Y-%m-%d %H:%M"),
            "o": round(float(r["Open"]), decimals),
            "h": round(float(r["High"]), decimals),
            "l": round(float(r["Low"]), decimals),
            "c": round(float(r["Close"]), decimals),
        }
        for ts, r in df_15m.iloc[-15:].iterrows()
    ]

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
        "engine_version": ENGINE_VERSION,
        "pair": pair,
        "category": cfg["cat"],
        "timeframe": "15M",
        "type": direction,
        "decision": direction,
        "strategy": strategy_name,
        "regime": regime_info["label"],
        "score": total_score,
        "confidence": total_score,
        "ref_close": round(ref_close, decimals),
        "entry": exec_entry,
        "sl": sl,
        "pips_sl": round(abs(exec_entry - sl), decimals),
        "tp1": tp1,
        "pips_tp1": round(abs(tp1 - exec_entry), decimals),
        "tp2": tp2,
        "rr_ratio": "1:2",
        "atr_closed": round(atr, decimals),
        "entry_extension_atr": entry_ext_atr,
        "execution_cost_model": friction["label"],
        "reason": f"[{regime_info['label']} • {strategy_name}] " + " + ".join(confirmations[:3]),
        "confirmations": confirmations,
        "conflicts": conflicts if conflicts else ["No major conflicting factors"],
        "invalidation_price": sl,
        "invalidation_reason": invalidation_reason,
        "data_source": data_source,
        "session": session_name,
        "signal_candle_time": trigger_ts.strftime("%Y-%m-%d %H:%M UTC"),
        "signal_candle_unix": int(trigger_ts.timestamp()),
        "signal_candle_ohlc": {
            "open": round(float(c_trig["Open"]), decimals),
            "high": round(float(c_trig["High"]), decimals),
            "low": round(float(c_trig["Low"]), decimals),
            "close": round(float(c_trig["Close"]), decimals),
        },
        "recent_15_candles": recent_15_ohlc,
        "candles": candles_window,
        "sparkline": [float(x) for x in df_15m["Close"].iloc[-24:].tolist()],
    }


# ==========================================
# V1.1 EXIT, EXPIRY & MFE/MAE ENGINE
# ==========================================
def _compute_r_multiple(direction: str, entry: float, sl: float, price: float) -> float:
    risk = abs(entry - sl)
    if risk <= 1e-12:
        return 0.0
    if direction == "BUY":
        return round((price - entry) / risk, 3)
    return round((entry - price) / risk, 3)


def evaluate_trade_exit(trade: dict, df_15m_raw: pd.DataFrame, now_utc: pd.Timestamp) -> dict:
    """
    Deterministic V1.1 trade lifecycle & smart exit evaluator (used by Live & Backtest).
    Enforces:
      - Two-Stage Expiry: 4h unfilled -> EXPIRED; 24h active -> TIME_EXIT_RECOMMENDED (TIMEOUT)
      - Conservative same-candle SL-first rule when tick data is unavailable
      - Smart Early Exit: WARNING (1 weakness) vs EXIT_RECOMMENDED (structural invalidation or >=2 confirmations)
    """
    df_15m = get_closed_candles(df_15m_raw, now_utc, BAR_MINUTES_15M)
    if df_15m is None or df_15m.empty:
        return {
            "decision": "HOLD",
            "status": trade.get("status", "PENDING"),
            "outcome_type": "OPEN",
            "unrealized_r": 0.0,
            "mfe_r": float(trade.get("mfe_r", 0.0) or 0.0),
            "mae_r": float(trade.get("mae_r", 0.0) or 0.0),
            "reasons": ["Waiting for closed 15M candle data"],
            "entry_filled": bool(trade.get("entry_filled", 0)),
        }

    df_15m = compute_indicators(df_15m)
    direction = trade["direction"]
    entry = float(trade["entry"])
    sl = float(trade["sl"])
    tp1 = float(trade["tp1"])
    tp2 = float(trade["tp2"])
    invalidation = float(trade.get("invalidation_level") or sl)

    created_ts = pd.Timestamp(trade["created_at"])
    if created_ts.tzinfo is None:
        created_ts = created_ts.tz_localize("UTC")
    else:
        created_ts = created_ts.tz_convert("UTC")

    if now_utc.tzinfo is None:
        now_utc = now_utc.tz_localize("UTC")
    else:
        now_utc = now_utc.tz_convert("UTC")

    unfilled_deadline = created_ts + pd.Timedelta(hours=UNFILLED_EXPIRY_HOURS)
    horizon_deadline = created_ts + pd.Timedelta(hours=ACTIVE_HORIZON_HOURS)

    entry_filled = bool(trade.get("entry_filled", 0))
    filled_ts_raw = trade.get("filled_at")
    filled_ts = None
    if filled_ts_raw:
        filled_ts = pd.Timestamp(filled_ts_raw)
        filled_ts = filled_ts.tz_localize("UTC") if filled_ts.tzinfo is None else filled_ts.tz_convert("UTC")

    # Candles since signal creation
    post_signal = df_15m[df_15m.index >= created_ts]

    # Stage 1: Check if entry has triggered prior to 4h expiry window
    if not entry_filled:
        check_df = post_signal[post_signal.index <= unfilled_deadline]
        for ts, row in check_df.iterrows():
            lo = float(row["Low"])
            hi = float(row["High"])
            if lo <= entry <= hi:
                entry_filled = True
                filled_ts = ts
                break

        if not entry_filled:
            if now_utc >= unfilled_deadline:
                return {
                    "decision": "EXPIRED",
                    "status": "EXPIRED",
                    "outcome_type": "EXPIRED",
                    "unrealized_r": 0.0,
                    "mfe_r": 0.0,
                    "mae_r": 0.0,
                    "entry_filled": False,
                    "reasons": [f"Entry not triggered within {UNFILLED_EXPIRY_HOURS}h window"],
                    "trigger_candle": {"time": df_15m.index[-1].isoformat(), "close": float(df_15m["Close"].iloc[-1])},
                }
            return {
                "decision": "HOLD",
                "status": "PENDING",
                "outcome_type": "PENDING",
                "unrealized_r": 0.0,
                "mfe_r": 0.0,
                "mae_r": 0.0,
                "entry_filled": False,
                "reasons": [f"Awaiting entry fill ({UNFILLED_EXPIRY_HOURS}h expiry window active)"],
            }

    # Stage 2: Active trade monitoring up to 24h horizon from signal creation
    active_start = filled_ts if filled_ts is not None else created_ts
    active_df = df_15m[(df_15m.index >= active_start) & (df_15m.index <= horizon_deadline)]

    mfe_r = float(trade.get("mfe_r", 0.0) or 0.0)
    mae_r = float(trade.get("mae_r", 0.0) or 0.0)

    for ts, row in active_df.iterrows():
        lo = float(row["Low"])
        hi = float(row["High"])
        cl = float(row["Close"])

        # Update MFE / MAE on every closed candle
        if direction == "BUY":
            bar_fav_r = _compute_r_multiple("BUY", entry, sl, hi)
            bar_adv_r = _compute_r_multiple("BUY", entry, sl, lo)
            sl_hit = lo <= sl
            tp1_hit = hi >= tp1
            tp2_hit = hi >= tp2
        else:
            bar_fav_r = _compute_r_multiple("SELL", entry, sl, lo)
            bar_adv_r = _compute_r_multiple("SELL", entry, sl, hi)
            sl_hit = hi >= sl
            tp1_hit = lo <= tp1
            tp2_hit = lo <= tp2

        mfe_r = max(mfe_r, bar_fav_r)
        mae_r = min(mae_r, bar_adv_r)

        # Conservative same-candle rule: SL checked first if both SL and TP touched in same bar
        if sl_hit:
            return {
                "decision": "SL_HIT",
                "status": "SL_HIT",
                "outcome_type": "LOSS",
                "unrealized_r": -1.0,
                "exit_price": sl,
                "mfe_r": mfe_r,
                "mae_r": min(mae_r, -1.0),
                "entry_filled": True,
                "filled_at": active_start.isoformat(),
                "reasons": ["Stop Loss hit (conservative same-candle SL-first check)"],
                "trigger_candle": {"time": ts.isoformat(), "open": float(row["Open"]), "high": hi, "low": lo, "close": cl},
            }

        if tp2_hit:
            r_tp2 = _compute_r_multiple(direction, entry, sl, tp2)
            return {
                "decision": "TP2_HIT",
                "status": "TP2_HIT",
                "outcome_type": "WIN",
                "unrealized_r": r_tp2,
                "exit_price": tp2,
                "mfe_r": max(mfe_r, r_tp2),
                "mae_r": mae_r,
                "entry_filled": True,
                "filled_at": active_start.isoformat(),
                "reasons": ["TP2 target reached"],
                "trigger_candle": {"time": ts.isoformat(), "open": float(row["Open"]), "high": hi, "low": lo, "close": cl},
            }

        if tp1_hit:
            r_tp1 = _compute_r_multiple(direction, entry, sl, tp1)
            return {
                "decision": "TP1_HIT",
                "status": "TP1_HIT",
                "outcome_type": "WIN",
                "unrealized_r": r_tp1,
                "exit_price": tp1,
                "mfe_r": max(mfe_r, r_tp1),
                "mae_r": mae_r,
                "entry_filled": True,
                "filled_at": active_start.isoformat(),
                "reasons": ["TP1 target reached"],
                "trigger_candle": {"time": ts.isoformat(), "open": float(row["Open"]), "high": hi, "low": lo, "close": cl},
            }

    # Evaluate latest closed candle for smart early exit signals (WARNING / EXIT_RECOMMENDED)
    latest = active_df.iloc[-1] if not active_df.empty else df_15m.iloc[-1]
    latest_ts = active_df.index[-1] if not active_df.empty else df_15m.index[-1]
    close_val = float(latest["Close"])
    ema20_val = float(latest["EMA20"]) if not math.isnan(latest["EMA20"]) else close_val
    rsi_val = float(latest["RSI"]) if not math.isnan(latest["RSI"]) else 50.0
    macd_h = float(latest["MACD_HIST"]) if not math.isnan(latest["MACD_HIST"]) else 0.0
    atr_val = float(latest["ATR"]) if not math.isnan(latest["ATR"]) and latest["ATR"] > 0 else abs(entry - sl) * 0.2

    curr_r = _compute_r_multiple(direction, entry, sl, close_val)
    exit_reasons = []
    weakness_reasons = []
    structural_break = False

    if direction == "BUY":
        if close_val < invalidation:
            structural_break = True
            exit_reasons.append(f"Closed candle below invalidation ({invalidation})")
        if close_val < ema20_val:
            weakness_reasons.append("Closed below 15M EMA20")
        if rsi_val < 38.0 or macd_h < 0:
            weakness_reasons.append("Bearish momentum shift (RSI/MACD)")
        if len(active_df) >= 6:
            recent_swing_lo = float(active_df["Low"].iloc[-6:-1].min())
            if close_val < recent_swing_lo - 0.25 * atr_val:
                exit_reasons.append("Bearish micro-structure break")
    else:
        if close_val > invalidation:
            structural_break = True
            exit_reasons.append(f"Closed candle above invalidation ({invalidation})")
        if close_val > ema20_val:
            weakness_reasons.append("Closed above 15M EMA20")
        if rsi_val > 62.0 or macd_h > 0:
            weakness_reasons.append("Bullish momentum shift (RSI/MACD)")
        if len(active_df) >= 6:
            recent_swing_hi = float(active_df["High"].iloc[-6:-1].max())
            if close_val > recent_swing_hi + 0.25 * atr_val:
                exit_reasons.append("Bullish micro-structure break")

    all_confirmations = exit_reasons + weakness_reasons
    trigger_payload = {
        "time": latest_ts.isoformat(),
        "open": float(latest["Open"]),
        "high": float(latest["High"]),
        "low": float(latest["Low"]),
        "close": close_val,
    }

    if structural_break or len(all_confirmations) >= 2:
        return {
            "decision": "EXIT_RECOMMENDED",
            "status": "EXIT_RECOMMENDED",
            "outcome_type": "EARLY_EXIT",
            "unrealized_r": curr_r,
            "exit_price": close_val,
            "mfe_r": mfe_r,
            "mae_r": mae_r,
            "entry_filled": True,
            "filled_at": active_start.isoformat(),
            "reasons": all_confirmations,
            "trigger_candle": trigger_payload,
        }

    # Check 24h active monitoring horizon timeout (never auto-marked WIN or LOSS)
    if now_utc >= horizon_deadline:
        return {
            "decision": "TIME_EXIT_RECOMMENDED",
            "status": "TIME_EXIT_RECOMMENDED",
            "outcome_type": "TIMEOUT",
            "unrealized_r": curr_r,
            "exit_price": close_val,
            "mfe_r": mfe_r,
            "mae_r": mae_r,
            "entry_filled": True,
            "filled_at": active_start.isoformat(),
            "reasons": [f"{ACTIVE_HORIZON_HOURS}h active horizon reached without TP/SL hit (TIMEOUT)"],
            "trigger_candle": trigger_payload,
        }

    if len(weakness_reasons) == 1:
        return {
            "decision": "WARNING",
            "status": "ACTIVE",
            "outcome_type": "OPEN",
            "unrealized_r": curr_r,
            "mfe_r": mfe_r,
            "mae_r": mae_r,
            "entry_filled": True,
            "filled_at": active_start.isoformat(),
            "reasons": weakness_reasons,
            "trigger_candle": trigger_payload,
        }

    return {
        "decision": "HOLD",
        "status": "ACTIVE",
        "outcome_type": "OPEN",
        "unrealized_r": curr_r,
        "mfe_r": mfe_r,
        "mae_r": mae_r,
        "entry_filled": True,
        "filled_at": active_start.isoformat(),
        "reasons": ["Trade structure intact within 24h horizon"],
        "trigger_candle": trigger_payload,
    }


def evaluate_post_exit_missed_tp(trade: dict, df_15m_raw: pd.DataFrame, now_utc: pd.Timestamp) -> dict:
    """
    Tracks MFE, MAE, and whether TP1/TP2 was subsequently reached within the full
    24-hour monitoring horizon from signal creation—even after early exit or SL.
    Applies conservative assumption if SL and TP occur in the same candle without tick data.
    """
    df_15m = get_closed_candles(df_15m_raw, now_utc, BAR_MINUTES_15M)
    created_ts = pd.Timestamp(trade["created_at"])
    created_ts = created_ts.tz_localize("UTC") if created_ts.tzinfo is None else created_ts.tz_convert("UTC")
    horizon_deadline = created_ts + pd.Timedelta(hours=ACTIVE_HORIZON_HOURS)

    closed_ts_raw = trade.get("closed_at")
    watch_from = created_ts
    if closed_ts_raw:
        c_ts = pd.Timestamp(closed_ts_raw)
        watch_from = c_ts.tz_localize("UTC") if c_ts.tzinfo is None else c_ts.tz_convert("UTC")

    window = df_15m[(df_15m.index >= watch_from) & (df_15m.index <= horizon_deadline)]
    direction = trade["direction"]
    entry = float(trade["entry"])
    sl = float(trade["sl"])
    tp1 = float(trade["tp1"])
    tp2 = float(trade["tp2"])

    mfe_r = float(trade.get("mfe_r", 0.0) or 0.0)
    mae_r = float(trade.get("mae_r", 0.0) or 0.0)
    missed_tp1 = int(trade.get("missed_tp1", 0) or 0)
    missed_tp2 = int(trade.get("missed_tp2", 0) or 0)

    for _, row in window.iterrows():
        hi = float(row["High"])
        lo = float(row["Low"])
        if direction == "BUY":
            mfe_r = max(mfe_r, _compute_r_multiple("BUY", entry, sl, hi))
            mae_r = min(mae_r, _compute_r_multiple("BUY", entry, sl, lo))
            sl_touched = lo <= sl
            tp1_touched = hi >= tp1
            tp2_touched = hi >= tp2
        else:
            mfe_r = max(mfe_r, _compute_r_multiple("SELL", entry, sl, lo))
            mae_r = min(mae_r, _compute_r_multiple("SELL", entry, sl, hi))
            sl_touched = hi >= sl
            tp1_touched = lo <= tp1
            tp2_touched = lo <= tp2

        # Conservative rule: if SL and TP both touched in same candle, assume SL happened first
        if sl_touched:
            continue
        if tp1_touched:
            missed_tp1 = 1
        if tp2_touched:
            missed_tp2 = 1

    still_watching = now_utc < horizon_deadline
    return {
        "mfe_r": mfe_r,
        "mae_r": mae_r,
        "missed_tp1": missed_tp1,
        "missed_tp2": missed_tp2,
        "post_exit_watch": 1 if still_watching else 0,
    }
