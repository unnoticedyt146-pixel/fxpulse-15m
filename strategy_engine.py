import math
import pandas as pd

# ==========================================
# FXPULSE 15M V1.2 ADAPTIVE ENGINE CONFIG
# ==========================================
ENGINE_VERSION = "V1.9-Phase9"  # V1.8-Phase7 + Phase 9 small-SL/big-TP: SL capped 2.0 ATR, TP1 1.5R (see phase9 EXPERIMENTS)
EXIT_ENGINE_VERSION = "V1.2-NoEarlyExit"
PHASE4_EXIT_OFF = True  # True: no EXIT_RECOMMENDED; TP/SL/48h time exit only
PHASE4_STRUCTURE_TPSL = False  # structure TP/SL tested in Phase 4/5, not selected
PHASE5_TP1_RR = 0.5  # Phase 5 close-TP (superseded by Phase 9 below; kept for reference)
PHASE5_TP2_RR = 1.0  # Phase 5 close-TP (superseded by Phase 9 below)
PHASE7_KEYLEVEL_BLOCK = True  # Phase 7 variant B: block if nearest opposing HTF level ahead < TP1 distance
PHASE9_SL_CAP_ATR = 2.0  # Phase 9 variant A cap2: SL distance = min(live SL distance, 2.0 x ATR) — small SL
PHASE9_TP1_RR = 1.5  # Phase 9: TP1 at 1.5R (big TP; backtest TP hit ~55%, exp +0.389/+0.359R OOS)
PHASE9_TP2_RR = 3.0  # Phase 9: TP2 at 3.0R = 2x TP1 RR (only reached on same-bar jump past TP1)

MAX_ENTRY_EXTENSION_ATR = 1.0     # Max distance from EMA20 / Active FVG / Retest Zone
PULLBACK_WINDOW_CANDLES = 6       # Max closed 15M candles after BOS to wait for pullback
MIN_BOS_DISPLACEMENT_ATR = 0.55   # Minimum body-close breakout beyond swing level
MIN_RR_RATIO = 1.45               # Phase 9: TP1 is 1.5R by construction; gate only guards rounding/friction
MIN_CONFLUENCE_SCORE = 75         # Valid setup threshold (75-84 Valid, 85-100 Strong)
WEAK_SETUP_SCORE = 65             # 65-74 -> WAIT; <65 -> REJECT

# V1.1 Lifecycle Constants
UNFILLED_EXPIRY_HOURS = 4
ACTIVE_HORIZON_HOURS = 48  # Phase 2 (V16): 48h horizon (was 24h)
BAR_MINUTES_15M = 15

# Regime-Adaptive Scoring Weights (Total = 100 per profile)
ADAPTIVE_WEIGHTS = {
    "TREND": {
        "trend": 20,
        "structure_bos": 15,
        "liquidity": 10,
        "fvg_pullback": 15,
        "momentum_volume": 10,
        "regime_vol": 10,
        "sr_context": 10,
        "session_context": 5,
        "execution_quality": 5,
    },
    "REVERSAL": {
        "trend": 5,
        "structure_bos": 20,
        "liquidity": 25,
        "fvg_pullback": 15,
        "momentum_volume": 10,
        "regime_vol": 5,
        "sr_context": 10,
        "session_context": 5,
        "execution_quality": 5,
    },
    "BREAKOUT": {
        "trend": 10,
        "structure_bos": 15,
        "liquidity": 5,
        "fvg_pullback": 10,
        "momentum_volume": 20,
        "regime_vol": 15,
        "sr_context": 10,
        "session_context": 5,
        "execution_quality": 10,
    },
}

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
def get_execution_friction(pair: str, cat: str, ref_price: float, spread_multiplier: float = 1.0) -> dict:
    mult = max(0.5, float(spread_multiplier or 1.0))
    if cat == "CRYPTO":
        half_spread = ref_price * 0.00025 * mult
        slippage = ref_price * 0.00020 * mult
        comm_rt = ref_price * 0.00080
        label = f"0.05% Spread ({mult:.1f}x) + 0.04% Slip + 0.08% Comm"
    elif pair in ("XAU/USD", "XAG/USD"):
        base_hs = 0.18 if pair == "XAU/USD" else 0.015
        base_sl = 0.12 if pair == "XAU/USD" else 0.010
        comm_rt = 0.07 if pair == "XAU/USD" else 0.005
        half_spread = base_hs * mult
        slippage = base_sl * mult
        label = f"Gold/Silver Spread ({mult:.1f}x) + Slip + Comm"
    elif cat == "METALS_INDICES":
        half_spread = 1.25 * mult
        slippage = 0.85 * mult
        comm_rt = 0.40
        label = f"Index Spread ({mult:.1f}x) + Slip + Comm"
    else:
        pip = 0.01 if "JPY" in pair else 0.0001
        half_spread = 0.6 * pip * mult
        slippage = 0.4 * pip * mult
        comm_rt = 0.5 * pip
        label = f"FX Spread ({mult:.1f}x) + Slip + Comm"

    return {
        "half_spread": half_spread,
        "slippage": slippage,
        "comm_rt": comm_rt,
        "spread_multiplier": mult,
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
# SESSION & HTF LIQUIDITY MAP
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


def build_htf_liquidity_map(df_1h: pd.DataFrame, df_4h: pd.DataFrame) -> dict:
    h1_high = float(df_1h["High"].iloc[-24:].max()) if len(df_1h) >= 24 else float(df_1h["High"].max())
    h1_low = float(df_1h["Low"].iloc[-24:].min()) if len(df_1h) >= 24 else float(df_1h["Low"].min())
    h4_high = float(df_4h["High"].iloc[-12:].max()) if len(df_4h) >= 12 else float(df_4h["High"].max())
    h4_low = float(df_4h["Low"].iloc[-12:].min()) if len(df_4h) >= 12 else float(df_4h["Low"].min())
    return {
        "h1_high": h1_high,
        "h1_low": h1_low,
        "h4_high": h4_high,
        "h4_low": h4_low,
        "nearest_resistance": min(h1_high, h4_high),
        "nearest_support": max(h1_low, h4_low),
    }


# ==========================================
# ACTIVE, UNMITIGATED FVG & BOS HELPERS
# ==========================================
def find_active_fvg(df_15m: pd.DataFrame, direction: str, lookback: int = 12) -> dict | None:
    n = len(df_15m)
    if n < lookback + 4:
        return None
    curr_close = float(df_15m["Close"].iloc[-1])

    for i in range(n - 2, n - lookback, -1):
        c1 = df_15m.iloc[i - 2]
        c3 = df_15m.iloc[i]

        if direction == "BUY":
            gap_low = float(c1["High"])
            gap_high = float(c3["Low"])
            if gap_high > gap_low:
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


def detect_bos_with_pullback(df_15m: pd.DataFrame, direction: str, atr: float) -> dict | None:
    n = len(df_15m)
    if n < 30:
        return None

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
# MARKET REGIME CLASSIFIER (CLOSED CANDLES)
# ==========================================
def detect_market_regime(df_15m: pd.DataFrame) -> dict:
    c = df_15m.iloc[-1]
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
            "profile": "REVERSAL",
            "adx": round(adx, 1),
            "atr_ratio": round(atr_ratio, 2),
            "strategy_route": "LIQUIDITY_REVERSAL",
        }

    if (close > box_high or close < box_low) and atr_ratio >= 1.15 and bb_w >= bb_w_prev * 1.08:
        return {
            "regime": "BREAKOUT",
            "label": "Breakout Market",
            "profile": "BREAKOUT",
            "adx": round(adx, 1),
            "atr_ratio": round(atr_ratio, 2),
            "strategy_route": "RANGE_BREAKOUT",
        }

    if atr_ratio < 0.60 and adx < 18:
        return {
            "regime": "LOW_VOLATILITY",
            "label": "Low Volatility",
            "profile": "TREND",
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
            "profile": "TREND",
            "adx": round(adx, 1),
            "atr_ratio": round(atr_ratio, 2),
            "strategy_route": "TREND_CONTINUATION",
        }

    if adx < 21.0 and 0.65 <= atr_ratio <= 1.45:
        return {
            "regime": "RANGING",
            "label": "Ranging Market",
            "profile": "REVERSAL",
            "adx": round(adx, 1),
            "atr_ratio": round(atr_ratio, 2),
            "strategy_route": "LIQUIDITY_REVERSAL",
        }

    return {
        "regime": "CHOPPY",
        "label": "Unclear / Choppy",
        "profile": "TREND",
        "adx": round(adx, 1),
        "atr_ratio": round(atr_ratio, 2),
        "strategy_route": "WAIT",
    }


def _weighted_points(profile_key: str, factor: str, ratio: float) -> int:
    weights = ADAPTIVE_WEIGHTS.get(profile_key, ADAPTIVE_WEIGHTS["TREND"])
    max_pts = weights.get(factor, 0)
    clamped = max(0.0, min(1.0, float(ratio)))
    return int(round(max_pts * clamped))


# ==========================================
# V1.2 UNIFIED EVALUATION ENGINE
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
    spread_multiplier: float = 1.0,
    daily_trend: str | None = None,
    high_impact_news_active: bool = False,
    active_exposure_count: int = 0,
    max_correlated_trades: int = 2,
) -> dict:
    """
    FXPulse 15M V1.2 Adaptive Validation Engine:
      - Layer 1: Mandatory Safety Gate
      - Layer 2: Strategy-Specific Confirmation (A: Trend, B: Reversal, C: Breakout)
      - Layer 3: Regime-Adaptive Evidence Scoring (0-100)
    """
    currency_strength = currency_strength or {}
    now_ts = pd.to_datetime(now_utc, utc=True, errors="coerce")
    if pd.isna(now_ts):
        now_ts = pd.Timestamp.now(tz="UTC")
    now_str = now_ts.strftime("%Y-%m-%d %H:%M UTC")
    session_name, session_ok, session_note = get_forex_session_context(cfg["cat"], now_ts)

    # --- LAYER 1: MANDATORY SAFETY GATE (DATA, SESSION, NEWS, EXPOSURE) ---
    mandatory_checks = {
        "closed_candle": False,
        "session_liquidity": bool(session_ok),
        "news_safety": not bool(high_impact_news_active),
        "exposure_limit": int(active_exposure_count or 0) < int(max_correlated_trades or 2),
        "spread_limit": float(spread_multiplier or 1.0) <= 2.2,
        "risk_reward": False,
    }

    if high_impact_news_active:
        return {
            "pair": pair,
            "decision": "REJECT",
            "gate_status": "BLOCKED_BY_MANDATORY_SAFETY",
            "mandatory_checks": mandatory_checks,
            "regime": "NEWS_RISK",
            "strategy": "None",
            "score": 0,
            "wait_reason": "High-impact news safety filter active — new entry blocked",
            "data_source": data_source,
            "updated_at": now_str,
        }

    if not mandatory_checks["exposure_limit"]:
        return {
            "pair": pair,
            "decision": "WAIT",
            "gate_status": "EXPOSURE_CAP_REACHED",
            "mandatory_checks": mandatory_checks,
            "regime": "EXPOSURE_LIMIT",
            "strategy": "None",
            "score": 0,
            "wait_reason": f"Correlated exposure cap ({active_exposure_count}/{max_correlated_trades}) reached",
            "data_source": data_source,
            "updated_at": now_str,
        }

    if not mandatory_checks["spread_limit"]:
        return {
            "pair": pair,
            "decision": "WAIT",
            "gate_status": "WIDE_SPREAD",
            "mandatory_checks": mandatory_checks,
            "regime": "SPREAD_FILTER",
            "strategy": "None",
            "score": 0,
            "wait_reason": f"Spread multiplier {spread_multiplier:.2f}x exceeds normal limit",
            "data_source": data_source,
            "updated_at": now_str,
        }

    df_15m = get_closed_candles(df_15m_raw, now_ts, 15)
    df_1h = get_closed_candles(df_1h_raw, now_ts, 60)

    if len(df_1h) < 80 or len(df_15m) < 80:
        return {
            "pair": pair,
            "decision": "WAIT",
            "gate_status": "INSUFFICIENT_DATA",
            "mandatory_checks": mandatory_checks,
            "regime": "DATA_UNAVAILABLE",
            "strategy": "None",
            "score": 0,
            "wait_reason": "Insufficient closed historical candles",
            "data_source": data_source,
            "updated_at": now_str,
        }

    df_4h_all = df_1h.resample("4h").agg({
        "Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"
    }).dropna()
    df_4h = get_closed_candles(df_4h_all, now_ts, 240)

    if len(df_4h) < 10:
        return {
            "pair": pair,
            "decision": "WAIT",
            "gate_status": "INSUFFICIENT_4H_DATA",
            "mandatory_checks": mandatory_checks,
            "regime": "DATA_UNAVAILABLE",
            "strategy": "None",
            "score": 0,
            "wait_reason": "Insufficient closed 4H candles for macro bias",
            "data_source": data_source,
            "updated_at": now_str,
        }

    mandatory_checks["closed_candle"] = True

    if not session_ok:
        return {
            "pair": pair,
            "decision": "WAIT",
            "gate_status": "ROLLOVER_PAUSED",
            "mandatory_checks": mandatory_checks,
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
    profile_key = regime_info["profile"]

    trigger_ts = df_15m.index[-1]
    c_trig = df_15m.iloc[-1]
    c_prev = df_15m.iloc[-2]

    ref_close = float(c_trig["Close"])
    atr = float(c_trig["ATR"])
    if atr <= 0 or math.isnan(atr):
        return {
            "pair": pair,
            "decision": "WAIT",
            "mandatory_checks": mandatory_checks,
            "regime": regime_info["label"],
            "strategy": "None",
            "score": 0,
            "wait_reason": "Closed-candle ATR unavailable",
            "data_source": data_source,
            "updated_at": now_str,
        }

    decimals = get_decimals(ref_close)
    friction = get_execution_friction(pair, cfg["cat"], ref_close, spread_multiplier=spread_multiplier)
    htf_map = build_htf_liquidity_map(df_1h, df_4h)

    bias_4h = "BUY" if float(df_4h["Close"].iloc[-1]) > float(df_4h["EMA20"].iloc[-1]) else "SELL"
    bias_1h = "BUY" if float(df_1h["Close"].iloc[-1]) > float(df_1h["EMA50"].iloc[-1]) else "SELL"
    bias_15m = "BUY" if ref_close > float(c_trig["EMA50"]) else "SELL"

    if route == "WAIT":
        return {
            "pair": pair,
            "decision": "WAIT",
            "mandatory_checks": mandatory_checks,
            "regime": regime_info["label"],
            "strategy": "No Strategy (Regime Filter)",
            "score": 35,
            "wait_reason": f"{regime_info['label']} (ADX {regime_info['adx']}, ATR {regime_info['atr_ratio']}x) — awaiting clear regime",
            "data_source": data_source,
            "updated_at": now_str,
        }

    confirmations = []
    conflicts = []
    evidence_breakdown = {}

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

    # --- LAYER 2: STRATEGY-SPECIFIC CONFIRMATION ---
    if route == "TREND_CONTINUATION":
        strategy_name = "Strategy A: Trend Continuation"
        cand_dir = "BUY" if (bias_1h == "BUY" and bias_15m == "BUY") else ("SELL" if (bias_1h == "SELL" and bias_15m == "SELL") else None)
        if not cand_dir:
            return {
                "pair": pair,
                "decision": "WAIT",
                "mandatory_checks": mandatory_checks,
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
                "mandatory_checks": mandatory_checks,
                "regime": regime_info["label"],
                "strategy": strategy_name,
                "score": 52,
                "wait_reason": f"No valid body-close BOS within {PULLBACK_WINDOW_CANDLES}-bar pullback window",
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
                "mandatory_checks": mandatory_checks,
                "regime": regime_info["label"],
                "strategy": strategy_name,
                "score": 58,
                "wait_reason": f"Pullback extension {ext_atr}x ATR from {zone_label} (> {MAX_ENTRY_EXTENSION_ATR}x ATR)",
                "data_source": data_source,
                "updated_at": now_str,
            }

        direction = cand_dir
        confirmations.append(f"Body-Close {direction} BOS ({bos_info['bars_ago']} bars ago) + Pullback")

        trend_ratio = 1.0 if bias_4h == direction else 0.55
        if bias_4h == direction:
            confirmations.append("4H & 1H Trend Direction Aligned")
        else:
            conflicts.append("4H counter-trend vs 1H/15M continuation")

        if direction == "BUY":
            swing_lo = bos_info["swing_low"]
            swept = swing_lo <= float(df_15m["Low"].iloc[-28:-14].min()) + 0.3 * atr
            liq_ratio = 1.0 if swept else 0.0
            if swept:
                confirmations.append("Optional Liquidity Sweep Confirmed")
            else:
                confirmations.append("Liquidity Sweep not required in Trend Continuation")

            fvg_ratio = 1.0 if in_fvg_zone else 0.85
            confirmations.append(f"Pullback into {zone_label}")

            mom_ok = (42 <= rsi <= 66) and (macd_hist >= macd_prev)
            mom_ratio = 1.0 if mom_ok else 0.55
            if not mom_ok:
                conflicts.append("Momentum confirmation still mild")

            raw_sl = min(swing_lo - 0.45 * atr, ref_close - 1.4 * atr)
            risk = ref_close - raw_sl
            raw_tp1 = ref_close + 2.0 * risk
            raw_tp2 = max(htf_map["h1_high"], ref_close + 3.0 * risk)
            invalidation_reason = f"15M candle close below HL ({round(raw_sl, decimals)})"
            room_to_target = htf_map["nearest_resistance"] - ref_close
            sr_ratio = 1.0 if room_to_target >= (1.5 * risk) else 0.55
            if sr_ratio < 1.0:
                conflicts.append("Nearby HTF resistance limits target space")
        else:
            swing_hi = bos_info["swing_high"]
            swept = swing_hi >= float(df_15m["High"].iloc[-28:-14].max()) - 0.3 * atr
            liq_ratio = 1.0 if swept else 0.0
            if swept:
                confirmations.append("Optional Buy-Side Sweep Confirmed")
            else:
                confirmations.append("Liquidity Sweep not required in Trend Continuation")

            fvg_ratio = 1.0 if in_fvg_zone else 0.85
            confirmations.append(f"Pullback into {zone_label}")

            mom_ok = (34 <= rsi <= 58) and (macd_hist <= macd_prev)
            mom_ratio = 1.0 if mom_ok else 0.55
            if not mom_ok:
                conflicts.append("Downward momentum confirmation mild")

            raw_sl = max(swing_hi + 0.45 * atr, ref_close + 1.4 * atr)
            risk = raw_sl - ref_close
            raw_tp1 = ref_close - 2.0 * risk
            raw_tp2 = min(htf_map["h1_low"], ref_close - 3.0 * risk)
            invalidation_reason = f"15M candle close above LH ({round(raw_sl, decimals)})"
            room_to_target = ref_close - htf_map["nearest_support"]
            sr_ratio = 1.0 if room_to_target >= (1.5 * risk) else 0.55
            if sr_ratio < 1.0:
                conflicts.append("Nearby HTF support limits target space")

        evidence_breakdown = {
            "trend": {"status": "PASS" if trend_ratio >= 0.9 else "PARTIAL", "pts": _weighted_points("TREND", "trend", trend_ratio), "max": ADAPTIVE_WEIGHTS["TREND"]["trend"]},
            "structure_bos": {"status": "PASS", "pts": _weighted_points("TREND", "structure_bos", 1.0), "max": ADAPTIVE_WEIGHTS["TREND"]["structure_bos"]},
            "liquidity": {"status": "PASS" if liq_ratio > 0 else "NOT_REQUIRED", "pts": _weighted_points("TREND", "liquidity", liq_ratio), "max": ADAPTIVE_WEIGHTS["TREND"]["liquidity"]},
            "fvg_pullback": {"status": "PASS", "pts": _weighted_points("TREND", "fvg_pullback", fvg_ratio), "max": ADAPTIVE_WEIGHTS["TREND"]["fvg_pullback"]},
            "momentum_volume": {"status": "PASS" if mom_ratio >= 0.9 else "PARTIAL", "pts": _weighted_points("TREND", "momentum_volume", mom_ratio), "max": ADAPTIVE_WEIGHTS["TREND"]["momentum_volume"]},
            "regime_vol": {"status": "PASS", "pts": _weighted_points("TREND", "regime_vol", 1.0), "max": ADAPTIVE_WEIGHTS["TREND"]["regime_vol"]},
            "sr_context": {"status": "PASS" if sr_ratio >= 0.9 else "PARTIAL", "pts": _weighted_points("TREND", "sr_context", sr_ratio), "max": ADAPTIVE_WEIGHTS["TREND"]["sr_context"]},
        }

    elif route == "LIQUIDITY_REVERSAL":
        strategy_name = "Strategy B: Liquidity Reversal"
        prior_low = float(df_15m["Low"].iloc[-36:-6].min())
        prior_high = float(df_15m["High"].iloc[-36:-6].max())
        sweep_window = df_15m.iloc[-5:]
        recent_low = float(sweep_window["Low"].min())
        recent_high = float(sweep_window["High"].max())

        bull_sweep = (recent_low < prior_low) and (ref_close > prior_low) and (ref_close > float(c_trig["Open"]))
        bear_sweep = (recent_high > prior_high) and (ref_close < prior_high) and (ref_close < float(c_trig["Open"]))

        if bull_sweep:
            local_hi = float(df_15m["High"].iloc[-6:-1].max())
            if ref_close <= local_hi:
                return {
                    "pair": pair,
                    "decision": "WAIT",
                    "mandatory_checks": mandatory_checks,
                    "regime": regime_info["label"],
                    "strategy": strategy_name,
                    "score": 56,
                    "wait_reason": f"Sell-side sweep (< {round(prior_low, decimals)}) closed back inside; awaiting CHoCH above {round(local_hi, decimals)}",
                    "data_source": data_source,
                    "updated_at": now_str,
                }
            direction = "BUY"
            confirmations.append(f"Sell-Side Sweep (< {round(prior_low, decimals)}) + Reclaimed + CHoCH Body Close")
            trend_ratio = 1.0 if bias_1h == "BUY" else 0.65
            if bias_1h != "BUY":
                confirmations.append("Reversal setup against prior 1H EMA50 slope (allowed)")

            active_fvg = find_active_fvg(df_15m, "BUY")
            zone_anchor = active_fvg["mid"] if active_fvg else ema20
            fvg_ratio = 1.0 if active_fvg else 0.75
            mom_ratio = 1.0 if (rsi <= 52 and macd_hist > macd_prev) else 0.6
            # Phase 2 (V16): Strategy B only at the range edge.
            if ref_close > prior_low + 1.0 * atr:
                return {
                    "pair": pair,
                    "decision": "WAIT",
                    "mandatory_checks": mandatory_checks,
                    "regime": regime_info["label"],
                    "strategy": strategy_name,
                    "score": 58,
                    "wait_reason": "Liquidity sweep reclaimed mid-range, not at range edge — no reversal",
                    "data_source": data_source,
                    "updated_at": now_str,
                }
            raw_sl = min(recent_low - 0.45 * atr, ref_close - 1.4 * atr)
            risk = ref_close - raw_sl
            raw_tp1 = ref_close + 2.0 * risk
            raw_tp2 = max(prior_high, ref_close + 3.0 * risk)
            invalidation_reason = f"Close below sweep wick low ({round(raw_sl, decimals)})"
            sr_ratio = 1.0 if (prior_high - ref_close) >= (1.5 * risk) else 0.65

        elif bear_sweep:
            local_lo = float(df_15m["Low"].iloc[-6:-1].min())
            if ref_close >= local_lo:
                return {
                    "pair": pair,
                    "decision": "WAIT",
                    "mandatory_checks": mandatory_checks,
                    "regime": regime_info["label"],
                    "strategy": strategy_name,
                    "score": 56,
                    "wait_reason": f"Buy-side sweep (> {round(prior_high, decimals)}) closed back inside; awaiting CHoCH below {round(local_lo, decimals)}",
                    "data_source": data_source,
                    "updated_at": now_str,
                }
            direction = "SELL"
            confirmations.append(f"Buy-Side Sweep (> {round(prior_high, decimals)}) + Reclaimed + CHoCH Body Close")
            trend_ratio = 1.0 if bias_1h == "SELL" else 0.65
            if bias_1h != "SELL":
                confirmations.append("Reversal setup against prior 1H EMA50 slope (allowed)")

            active_fvg = find_active_fvg(df_15m, "SELL")
            zone_anchor = active_fvg["mid"] if active_fvg else ema20
            fvg_ratio = 1.0 if active_fvg else 0.75
            mom_ratio = 1.0 if (rsi >= 48 and macd_hist < macd_prev) else 0.6
            # Phase 2 (V16): Strategy B only at the range edge.
            if ref_close < prior_high - 1.0 * atr:
                return {
                    "pair": pair,
                    "decision": "WAIT",
                    "mandatory_checks": mandatory_checks,
                    "regime": regime_info["label"],
                    "strategy": strategy_name,
                    "score": 58,
                    "wait_reason": "Liquidity sweep reclaimed mid-range, not at range edge — no reversal",
                    "data_source": data_source,
                    "updated_at": now_str,
                }
            raw_sl = max(recent_high + 0.45 * atr, ref_close + 1.4 * atr)
            risk = raw_sl - ref_close
            raw_tp1 = ref_close - 2.0 * risk
            raw_tp2 = min(prior_low, ref_close - 3.0 * risk)
            invalidation_reason = f"Close above sweep wick high ({round(raw_sl, decimals)})"
            sr_ratio = 1.0 if (ref_close - prior_low) >= (1.5 * risk) else 0.65

        if direction:
            evidence_breakdown = {
                "trend": {"status": "PASS" if trend_ratio >= 0.9 else "PARTIAL", "pts": _weighted_points("REVERSAL", "trend", trend_ratio), "max": ADAPTIVE_WEIGHTS["REVERSAL"]["trend"]},
                "structure_bos": {"status": "PASS", "pts": _weighted_points("REVERSAL", "structure_bos", 1.0), "max": ADAPTIVE_WEIGHTS["REVERSAL"]["structure_bos"]},
                "liquidity": {"status": "PASS", "pts": _weighted_points("REVERSAL", "liquidity", 1.0), "max": ADAPTIVE_WEIGHTS["REVERSAL"]["liquidity"]},
                "fvg_pullback": {"status": "PASS" if fvg_ratio >= 0.9 else "PARTIAL", "pts": _weighted_points("REVERSAL", "fvg_pullback", fvg_ratio), "max": ADAPTIVE_WEIGHTS["REVERSAL"]["fvg_pullback"]},
                "momentum_volume": {"status": "PASS" if mom_ratio >= 0.9 else "PARTIAL", "pts": _weighted_points("REVERSAL", "momentum_volume", mom_ratio), "max": ADAPTIVE_WEIGHTS["REVERSAL"]["momentum_volume"]},
                "regime_vol": {"status": "PASS", "pts": _weighted_points("REVERSAL", "regime_vol", 1.0), "max": ADAPTIVE_WEIGHTS["REVERSAL"]["regime_vol"]},
                "sr_context": {"status": "PASS" if sr_ratio >= 0.9 else "PARTIAL", "pts": _weighted_points("REVERSAL", "sr_context", sr_ratio), "max": ADAPTIVE_WEIGHTS["REVERSAL"]["sr_context"]},
            }

    elif route == "RANGE_BREAKOUT":
        strategy_name = "Strategy C: Range Breakout"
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

            if b_close > box_high + (0.45 * atr) and (b_body / b_range) >= 0.55:
                if ref_close > box_high and abs(ref_close - box_high) <= (MAX_ENTRY_EXTENSION_ATR * atr):
                    direction = "BUY"
                    zone_anchor = box_high
                    confirmations.append(f"Range High ({round(box_high, decimals)}) Breakout & Retest Holding")
                    trend_ratio = 1.0 if bias_1h == "BUY" else 0.55
                    mom_ratio = 1.0 if rsi < 74 and macd_hist >= macd_prev else 0.6
                    raw_sl = min(box_high - 0.65 * atr, ref_close - 1.4 * atr)
                    risk = ref_close - raw_sl
                    raw_tp1 = ref_close + 2.0 * risk
                    raw_tp2 = ref_close + 3.0 * risk
                    invalidation_reason = f"Failed breakout — close back below {round(box_high, decimals)}"
                    sr_ratio = 1.0
                    break

            elif b_close < box_low - (0.45 * atr) and (b_body / b_range) >= 0.55:
                if ref_close < box_low and abs(box_low - ref_close) <= (MAX_ENTRY_EXTENSION_ATR * atr):
                    direction = "SELL"
                    zone_anchor = box_low
                    confirmations.append(f"Range Low ({round(box_low, decimals)}) Breakdown & Retest Holding")
                    trend_ratio = 1.0 if bias_1h == "SELL" else 0.55
                    mom_ratio = 1.0 if rsi > 26 and macd_hist <= macd_prev else 0.6
                    raw_sl = max(box_low + 0.65 * atr, ref_close + 1.4 * atr)
                    risk = raw_sl - ref_close
                    raw_tp1 = ref_close - 2.0 * risk
                    raw_tp2 = ref_close - 3.0 * risk
                    invalidation_reason = f"Failed breakdown — close back above {round(box_low, decimals)}"
                    sr_ratio = 1.0
                    break

        if direction:
            evidence_breakdown = {
                "trend": {"status": "PASS" if trend_ratio >= 0.9 else "PARTIAL", "pts": _weighted_points("BREAKOUT", "trend", trend_ratio), "max": ADAPTIVE_WEIGHTS["BREAKOUT"]["trend"]},
                "structure_bos": {"status": "PASS", "pts": _weighted_points("BREAKOUT", "structure_bos", 1.0), "max": ADAPTIVE_WEIGHTS["BREAKOUT"]["structure_bos"]},
                "liquidity": {"status": "NOT_REQUIRED", "pts": _weighted_points("BREAKOUT", "liquidity", 0.0), "max": ADAPTIVE_WEIGHTS["BREAKOUT"]["liquidity"]},
                "fvg_pullback": {"status": "PASS", "pts": _weighted_points("BREAKOUT", "fvg_pullback", 0.9), "max": ADAPTIVE_WEIGHTS["BREAKOUT"]["fvg_pullback"]},
                "momentum_volume": {"status": "PASS" if mom_ratio >= 0.9 else "PARTIAL", "pts": _weighted_points("BREAKOUT", "momentum_volume", mom_ratio), "max": ADAPTIVE_WEIGHTS["BREAKOUT"]["momentum_volume"]},
                "regime_vol": {"status": "PASS", "pts": _weighted_points("BREAKOUT", "regime_vol", 1.0), "max": ADAPTIVE_WEIGHTS["BREAKOUT"]["regime_vol"]},
                "sr_context": {"status": "PASS", "pts": _weighted_points("BREAKOUT", "sr_context", sr_ratio), "max": ADAPTIVE_WEIGHTS["BREAKOUT"]["sr_context"]},
            }

    if not direction:
        return {
            "pair": pair,
            "decision": "WAIT",
            "mandatory_checks": mandatory_checks,
            "regime": regime_info["label"],
            "strategy": strategy_name or "Regime Scanner",
            "score": 46,
            "wait_reason": f"In {regime_info['label']}, awaiting strategy-specific confirmation within {MAX_ENTRY_EXTENSION_ATR}x ATR",
            "data_source": data_source,
            "updated_at": now_str,
        }

    # Phase 2 (V16): 1D TREND GATE. No counter-trend trades. The daily
    # trend decides; 1H/4H are context only. daily_trend=None (not wired
    # up, e.g. old bot.py) means "no gate" so the engine still runs.
    if daily_trend in ("BUY", "SELL") and direction != daily_trend:
        return {
            "pair": pair,
            "decision": "WAIT",
            "mandatory_checks": mandatory_checks,
            "regime": regime_info["label"],
            "strategy": strategy_name,
            "score": 50,
            "wait_reason": f"1D trend gate — daily trend is {daily_trend}, signal is {direction} (counter-trend blocked)",
            "data_source": data_source,
            "updated_at": now_str,
        }

    entry_ext_atr = round(abs(ref_close - zone_anchor) / atr, 2)
    if entry_ext_atr > MAX_ENTRY_EXTENSION_ATR:
        return {
            "pair": pair,
            "decision": "WAIT",
            "mandatory_checks": mandatory_checks,
            "regime": regime_info["label"],
            "strategy": strategy_name,
            "score": 55,
            "wait_reason": f"Entry extension {entry_ext_atr}x ATR exceeds {MAX_ENTRY_EXTENSION_ATR}x ATR limit",
            "data_source": data_source,
            "updated_at": now_str,
        }

    # Session & Execution Quality scores
    sess_ratio = 1.0 if session_name in ("London / NY Overlap", "London Session", "New York Session", "24/7 Global Crypto") else 0.65
    exec_ratio = 1.0 if spread_multiplier <= 1.25 else 0.7

    if cfg["cat"] == "CRYPTO" and pair != "BTC/USD" and btc_bias != direction:
        conflicts.append(f"Diverges from BTC Bias ({btc_bias})")
    elif cfg["cat"] == "FOREX" and "/" in pair:
        base_c, quote_c = pair.split("/")
        b_str = currency_strength.get(base_c, 0.0)
        q_str = currency_strength.get(quote_c, 0.0)
        if (direction == "BUY" and b_str >= q_str) or (direction == "SELL" and b_str <= q_str):
            confirmations.append(f"Relative Strength Supports {direction} ({base_c} vs {quote_c})")

    evidence_breakdown["session_context"] = {
        "status": "PASS" if sess_ratio >= 0.9 else "PARTIAL",
        "pts": _weighted_points(profile_key, "session_context", sess_ratio),
        "max": ADAPTIVE_WEIGHTS[profile_key]["session_context"],
    }
    evidence_breakdown["execution_quality"] = {
        "status": "PASS" if exec_ratio >= 0.9 else "PARTIAL",
        "pts": _weighted_points(profile_key, "execution_quality", exec_ratio),
        "max": ADAPTIVE_WEIGHTS[profile_key]["execution_quality"],
    }

    total_score = min(100, sum(item["pts"] for item in evidence_breakdown.values()))

    cost = friction["total_entry_cost"]
    # Phase 9 variant A cap2 (user-directed small SL / big TP, backtested
    # in phase9/EXPERIMENTS.md): SL distance = min(live SL distance,
    # PHASE9_SL_CAP_ATR x ATR); TP1 1.5R, TP2 3.0R. Key-level block below
    # generalises to the new TP1 distance, exactly as backtested.
    if direction == "BUY":
        exec_entry = round(ref_close + cost, decimals)
        sl = round(raw_sl, decimals)
        sl_dist = exec_entry - sl
        if sl_dist > PHASE9_SL_CAP_ATR * atr:
            sl_dist = PHASE9_SL_CAP_ATR * atr
            sl = round(exec_entry - sl_dist, decimals)
            sl_dist = exec_entry - sl
        tp1 = round(exec_entry + PHASE9_TP1_RR * sl_dist, decimals)
        tp2 = round(exec_entry + PHASE9_TP2_RR * sl_dist, decimals)
    else:
        exec_entry = round(ref_close - cost, decimals)
        sl = round(raw_sl, decimals)
        sl_dist = sl - exec_entry
        if sl_dist > PHASE9_SL_CAP_ATR * atr:
            sl_dist = PHASE9_SL_CAP_ATR * atr
            sl = round(exec_entry + sl_dist, decimals)
            sl_dist = sl - exec_entry
        tp1 = round(exec_entry - PHASE9_TP1_RR * sl_dist, decimals)
        tp2 = round(exec_entry - PHASE9_TP2_RR * sl_dist, decimals)

    if sl_dist <= 0:
        return {
            "pair": pair,
            "decision": "REJECT",
            "mandatory_checks": mandatory_checks,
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
            "mandatory_checks": mandatory_checks,
            "regime": regime_info["label"],
            "strategy": strategy_name,
            "score": total_score,
            "wait_reason": f"Net R:R after friction ({rr_val}:1) < {MIN_RR_RATIO}:1",
            "data_source": data_source,
            "updated_at": now_str,
        }

    mandatory_checks["risk_reward"] = True

    # Phase 7 variant B (key-level block): pro traders do not buy into
    # nearby resistance / sell into nearby support. Block when the
    # nearest opposing HTF level AHEAD of entry (H1 24-bar / H4 12-bar
    # extremes from build_htf_liquidity_map) is closer than the TP1
    # distance (0.5R) — price would reach the level before TP1. A level
    # already behind entry is broken, not opposing, and does not block.
    # Backtest: phase7/EXPERIMENTS.md (expectancy +0.110R/+0.102R vs
    # baseline +0.109R/+0.096R, but ~half the trades and total R; the
    # gain is within noise and NOT from the blocked subset, which was
    # profitable in baseline — deploy only with eyes open).
    if PHASE7_KEYLEVEL_BLOCK:
        if direction == "BUY":
            ahead = [lv - exec_entry for lv in (htf_map["h1_high"], htf_map["h4_high"])
                     if lv > exec_entry]
        else:
            ahead = [exec_entry - lv for lv in (htf_map["h1_low"], htf_map["h4_low"])
                     if lv < exec_entry]
        if ahead and min(ahead) < PHASE9_TP1_RR * sl_dist:
            return {
                "pair": pair,
                "decision": "WAIT",
                "mandatory_checks": mandatory_checks,
                "regime": regime_info["label"],
                "strategy": strategy_name,
                "score": total_score,
                "wait_reason": (
                    f"Key-level block — opposing HTF level "
                    f"{round(min(ahead) / sl_dist, 2)}R ahead is closer "
                    f"than TP1 ({PHASE9_TP1_RR:g}R)"),
                "data_source": data_source,
                "updated_at": now_str,
            }

    if total_score < WEAK_SETUP_SCORE:
        decision_out = "REJECT"
        wait_msg = f"Score {total_score}/100 below {WEAK_SETUP_SCORE}"
    elif total_score < MIN_CONFLUENCE_SCORE:
        decision_out = "WAIT"
        wait_msg = f"Score {total_score}/100 in 65-74 zone — awaiting stronger confirmation"
    else:
        decision_out = direction
        wait_msg = ""

    setup_tier = "STRONG_SETUP" if total_score >= 85 else ("VALID_SETUP" if total_score >= 75 else "WEAK_SETUP")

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
        "decision": decision_out,
        "setup_tier": setup_tier,
        "wait_reason": wait_msg,
        "strategy": strategy_name,
        "regime": regime_info["label"],
        "score": total_score,
        "confidence": total_score,
        "evidence_breakdown": evidence_breakdown,
        "mandatory_checks": mandatory_checks,
        "htf_liquidity_map": htf_map,
        "ref_close": round(ref_close, decimals),
        "entry": exec_entry,
        "sl": sl,
        "pips_sl": round(abs(exec_entry - sl), decimals),
        "tp1": tp1,
        "pips_tp1": round(abs(tp1 - exec_entry), decimals),
        "tp2": tp2,
        "rr_ratio": f"1:{PHASE9_TP1_RR:g}",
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
    direction = str(trade.get("direction") or trade.get("type") or "BUY").upper()
    entry = float(trade["entry"])
    sl = float(trade["sl"])
    tp1 = float(trade["tp1"])
    tp2 = float(trade["tp2"])
    invalidation = float(trade.get("invalidation_level") or sl)

    now_ts = pd.to_datetime(now_utc, utc=True, errors="coerce")
    if pd.isna(now_ts):
        now_ts = pd.Timestamp.now(tz="UTC")

    created_ts = pd.to_datetime(trade.get("created_at"), utc=True, errors="coerce")
    if pd.isna(created_ts):
        created_ts = now_ts - pd.Timedelta(hours=1)

    unfilled_deadline = created_ts + pd.Timedelta(hours=UNFILLED_EXPIRY_HOURS)
    horizon_deadline = created_ts + pd.Timedelta(hours=ACTIVE_HORIZON_HOURS)

    entry_filled = bool(trade.get("entry_filled", 0))
    filled_ts_raw = trade.get("filled_at")
    filled_ts = None
    if filled_ts_raw:
        parsed_filled = pd.to_datetime(filled_ts_raw, utc=True, errors="coerce")
        if not pd.isna(parsed_filled):
            filled_ts = parsed_filled

    post_signal = df_15m[df_15m.index >= created_ts]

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
            if now_ts >= unfilled_deadline:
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

    active_start = filled_ts if filled_ts is not None else created_ts
    active_df = df_15m[(df_15m.index >= active_start) & (df_15m.index <= horizon_deadline)]

    mfe_r = float(trade.get("mfe_r", 0.0) or 0.0)
    mae_r = float(trade.get("mae_r", 0.0) or 0.0)

    for ts, row in active_df.iterrows():
        lo = float(row["Low"])
        hi = float(row["High"])
        cl = float(row["Close"])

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

    if (structural_break or len(all_confirmations) >= 2) and not PHASE4_EXIT_OFF:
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

    if now_ts >= horizon_deadline:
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
    now_ts = pd.to_datetime(now_utc, utc=True, errors="coerce")
    if pd.isna(now_ts):
        now_ts = pd.Timestamp.now(tz="UTC")

    df_15m = get_closed_candles(df_15m_raw, now_ts, BAR_MINUTES_15M)
    created_ts = pd.to_datetime(trade.get("created_at"), utc=True, errors="coerce")
    if pd.isna(created_ts):
        created_ts = now_ts - pd.Timedelta(hours=1)

    horizon_deadline = created_ts + pd.Timedelta(hours=ACTIVE_HORIZON_HOURS)

    closed_ts_raw = trade.get("closed_at") or trade.get("exit_time")
    watch_from = created_ts
    if closed_ts_raw:
        c_ts = pd.to_datetime(closed_ts_raw, utc=True, errors="coerce")
        if not pd.isna(c_ts):
            watch_from = c_ts

    window = df_15m[(df_15m.index >= watch_from) & (df_15m.index <= horizon_deadline)] if not df_15m.empty else pd.DataFrame()
    direction = str(trade.get("direction") or trade.get("type") or "BUY").upper()
    entry = float(trade.get("entry") or 0.0)
    sl = float(trade.get("sl") or 0.0)
    tp1 = float(trade.get("tp1") or 0.0)
    tp2 = float(trade.get("tp2") or 0.0)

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

        if sl_touched:
            continue
        if tp1_touched:
            missed_tp1 = 1
        if tp2_touched:
            missed_tp2 = 1

    still_watching = now_ts < horizon_deadline
    return {
        "mfe_r": mfe_r,
        "mae_r": mae_r,
        "missed_tp1": missed_tp1,
        "missed_tp2": missed_tp2,
        "post_exit_watch": 1 if still_watching else 0,
    }


def build_signal_calibration_report(closed_trades: list[dict]) -> dict:
    """
    Read-only calibration summary across strategy, score bucket, session, and pair.
    Does not mutate live entry rules automatically.
    """
    buckets = {}
    for t in closed_trades or []:
        key = f"{t.get('strategy', 'Unknown')} | {t.get('session', 'Unknown')} | {t.get('pair', 'Unknown')}"
        r_val = float(t.get("realized_r", t.get("unrealized_r", 0.0)) or 0.0)
        entry = buckets.setdefault(key, {"trades": 0, "wins": 0, "sum_r": 0.0})
        entry["trades"] += 1
        if r_val > 0:
            entry["wins"] += 1
        entry["sum_r"] = round(entry["sum_r"] + r_val, 3)

    summary = []
    for k, v in buckets.items():
        avg_r = round(v["sum_r"] / v["trades"], 3) if v["trades"] else 0.0
        win_rate = round((v["wins"] / v["trades"]) * 100.0, 1) if v["trades"] else 0.0
        summary.append({
            "bucket": k,
            "trades": v["trades"],
            "win_rate_pct": win_rate,
            "expectancy_r": avg_r,
        })
    summary.sort(key=lambda x: x["expectancy_r"], reverse=True)
    return {"buckets": summary, "total_evaluated": len(closed_trades or [])}
