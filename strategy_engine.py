import math
import pandas as pd

# ==========================================
# FXPULSE 15M V2.5 BTC+GOLD ONLY DAY-CANDLE + ZONE-BREAKOUT (NO CAP)
# User 2026-12-15: 'ar btc ar gould sudhu signal din' — new signals
# ONLY BTC/USD and XAU/USD (Gold). ALL_PAIRS kept so pre-existing
# active signals on other pairs still track to TP/SL/time exit.
# ==========================================
# User-directed replacement (2026-12-12): Trading Chart playlist rules
# only, old V1.9-Phase9 entry rules removed. Backtest (phase11/
# EXPERIMENTS.md): base RR1:2 TP hit 26.7%/31.3%, expectancy
# -0.198R/-0.061R OOS — WORSE than V1.9 cap2 (+0.389/+0.359R).
# Deployed as user preference experiment, least-bad variant:
# playlist base RR1:2. Daily cap removed 2026-12-13 at user
# direction: unlimited signals if quality gates pass. Rollback: restore
# phase11/backup/strategy_engine_V1.9-Phase9.py.
ENGINE_VERSION = "V2.7.1-TrendMemoryFix"
EXIT_ENGINE_VERSION = "V1.2-NoEarlyExit"
PHASE4_EXIT_OFF = True  # no EXIT_RECOMMENDED; TP/SL/48h time exit only

PLAYLIST_TP1_RR = 2.0   # playlist minimum RR 1:2
PLAYLIST_TP2_RR = 3.0   # playlist target RR 1:3
PLAYLIST_SL_MIN_ATR = 0.3
# User 2026-12-16: 'tp theke sl beshi ekhon' — SL was >= TP1 distance
# (breakout TP1 was halfway to a 2R TP2 = 1R, site labelled 1:2).
# Small SL only: cap SL distance, TP1 >= 2R, TP2 >= 3R, hard guard.
PLAYLIST_SL_MAX_ATR = 1.5
BREAKOUT_SL_BUFFER_ATR = 0.15  # beyond real invalidation (swing/zone edge)
# V2.7 market-aware (user 2026-12-16: 'amni sudhu sl choto tp boro
# dile to hobe na market sob dekhe to dite hobe'): TP is NOT forced
# 2R/3R. TP1/TP2 sit just before real opposing S/R zones / prior
# HH-LL liquidity. If the first opposing wall is too close there is
# no room -> WAIT, never aim TP through a wall. SL sits beyond real
# invalidation (retest swing HL/LH or broken-zone edge) + buffer;
# if that is naturally wide -> WAIT, never squeeze SL into noise.
MARKET_TP1_MIN_R = 1.8    # first wall must give at least this room
MARKET_TP_BUFFER_ATR = 0.10  # TP just before the opposing zone edge
MARKET_MAX_ENTRY_EXTENSION_ATR = 1.0  # don't chase far from zone
MARKET_ATR_SPIKE_RATIO = 1.8  # ATR vs its 50-bar mean: news/spike skip
PLAYLIST_CONFIRM_WINDOW = 8      # 15m bars after zone touch
PLAYLIST_ZONE_EXPIRY_DAYS = 21
MIN_RR_RATIO = 1.95

UNFILLED_EXPIRY_HOURS = 4
ACTIVE_HORIZON_HOURS = 48
BAR_MINUTES_15M = 15

ALL_PAIRS = {
    # Crypto (24/7)
    "BTC/USD": {"yf": "BTC-USD",  "bybit": "BTCUSDT",  "cat": "CRYPTO"},
    "ETH/USD": {"yf": "ETH-USD",  "bybit": "ETHUSDT",  "cat": "CRYPTO"},
    "SOL/USD": {"yf": "SOL-USD",  "bybit": "SOLUSDT",  "cat": "CRYPTO"},
    "XRP/USD": {"yf": "XRP-USD",  "bybit": "XRPUSDT",  "cat": "CRYPTO"},
    "BNB/USD": {"yf": "BNB-USD",  "bybit": "BNBUSDT",  "cat": "CRYPTO"},
    # Expanded 2026-12-13 (user: add TON + all major coins; Yahoo
    # tickers verified 15m/1H/1D, suffixed where Yahoo needs it).
    "TON/USD": {"yf": "TON11419-USD", "bybit": "TONUSDT", "cat": "CRYPTO"},
    "ADA/USD": {"yf": "ADA-USD", "bybit": "ADAUSDT", "cat": "CRYPTO"},
    "DOGE/USD": {"yf": "DOGE-USD", "bybit": "DOGEUSDT", "cat": "CRYPTO"},
    "AVAX/USD": {"yf": "AVAX-USD", "bybit": "AVAXUSDT", "cat": "CRYPTO"},
    "LINK/USD": {"yf": "LINK-USD", "bybit": "LINKUSDT", "cat": "CRYPTO"},
    "DOT/USD": {"yf": "DOT-USD", "bybit": "DOTUSDT", "cat": "CRYPTO"},
    "NEAR/USD": {"yf": "NEAR-USD", "bybit": "NEARUSDT", "cat": "CRYPTO"},
    "LTC/USD": {"yf": "LTC-USD", "bybit": "LTCUSDT", "cat": "CRYPTO"},
    "BCH/USD": {"yf": "BCH-USD", "bybit": "BCHUSDT", "cat": "CRYPTO"},
    "UNI/USD": {"yf": "UNI7083-USD", "bybit": "UNIUSDT", "cat": "CRYPTO"},
    "ATOM/USD": {"yf": "ATOM-USD", "bybit": "ATOMUSDT", "cat": "CRYPTO"},
    "FIL/USD": {"yf": "FIL-USD", "bybit": "FILUSDT", "cat": "CRYPTO"},
    "APT/USD": {"yf": "APT21794-USD", "bybit": "APTUSDT", "cat": "CRYPTO"},
    "ARB/USD": {"yf": "ARB11841-USD", "bybit": "ARBUSDT", "cat": "CRYPTO"},
    "OP/USD": {"yf": "OP-USD", "bybit": "OPUSDT", "cat": "CRYPTO"},
    "INJ/USD": {"yf": "INJ-USD", "bybit": "INJUSDT", "cat": "CRYPTO"},
    "SUI/USD": {"yf": "SUI20947-USD", "bybit": "SUIUSDT", "cat": "CRYPTO"},
    "PEPE/USD": {"yf": "PEPE24478-USD", "bybit": "PEPEUSDT", "cat": "CRYPTO"},
    "SHIB/USD": {"yf": "SHIB-USD", "bybit": "SHIBUSDT", "cat": "CRYPTO"},
    "TRX/USD": {"yf": "TRX-USD", "bybit": "TRXUSDT", "cat": "CRYPTO"},
    "XLM/USD": {"yf": "XLM-USD", "bybit": "XLMUSDT", "cat": "CRYPTO"},
    "HBAR/USD": {"yf": "HBAR-USD", "bybit": "HBARUSDT", "cat": "CRYPTO"},
    "ICP/USD": {"yf": "ICP-USD", "bybit": "ICPUSDT", "cat": "CRYPTO"},
    "ETC/USD": {"yf": "ETC-USD", "bybit": "ETCUSDT", "cat": "CRYPTO"},
    "AAVE/USD": {"yf": "AAVE-USD", "bybit": "AAVEUSDT", "cat": "CRYPTO"},
    "MKR/USD": {"yf": "MKR-USD", "bybit": "MKRUSDT", "cat": "CRYPTO"},
    "GRT/USD": {"yf": "GRT6719-USD", "bybit": "GRTUSDT", "cat": "CRYPTO"},
    "ALGO/USD": {"yf": "ALGO-USD", "bybit": "ALGOUSDT", "cat": "CRYPTO"},
    "VET/USD": {"yf": "VET-USD", "bybit": "VETUSDT", "cat": "CRYPTO"},
    "SEI/USD": {"yf": "SEI-USD", "bybit": "SEIUSDT", "cat": "CRYPTO"},
    "TIA/USD": {"yf": "TIA-USD", "bybit": "TIAUSDT", "cat": "CRYPTO"},
    "RUNE/USD": {"yf": "RUNE-USD", "bybit": "RUNEUSDT", "cat": "CRYPTO"},
    "STX/USD": {"yf": "STX4847-USD", "bybit": "STXUSDT", "cat": "CRYPTO"},
    "IMX/USD": {"yf": "IMX10603-USD", "bybit": "IMXUSDT", "cat": "CRYPTO"},
    "SAND/USD": {"yf": "SAND-USD", "bybit": "SANDUSDT", "cat": "CRYPTO"},
    "MANA/USD": {"yf": "MANA-USD", "bybit": "MANAUSDT", "cat": "CRYPTO"},
    "AXS/USD": {"yf": "AXS-USD", "bybit": "AXSUSDT", "cat": "CRYPTO"},
    "FLOW/USD": {"yf": "FLOW-USD", "bybit": "FLOWUSDT", "cat": "CRYPTO"},
    "XTZ/USD": {"yf": "XTZ-USD", "bybit": "XTZUSDT", "cat": "CRYPTO"},
    "EOS/USD": {"yf": "EOS-USD", "bybit": "EOSUSDT", "cat": "CRYPTO"},
    "KAVA/USD": {"yf": "KAVA-USD", "bybit": "KAVAUSDT", "cat": "CRYPTO"},
    "ZEC/USD": {"yf": "ZEC-USD", "bybit": "ZECUSDT", "cat": "CRYPTO"},
    "DASH/USD": {"yf": "DASH-USD", "bybit": "DASHUSDT", "cat": "CRYPTO"},
    "WLD/USD": {"yf": "WLD-USD", "bybit": "WLDUSDT", "cat": "CRYPTO"},
    "JUP/USD": {"yf": "JUP29210-USD", "bybit": "JUPUSDT", "cat": "CRYPTO"},
    "PYTH/USD": {"yf": "PYTH-USD", "bybit": "PYTHUSDT", "cat": "CRYPTO"},
    "ONDO/USD": {"yf": "ONDO-USD", "bybit": "ONDOUSDT", "cat": "CRYPTO"},
    "ENA/USD": {"yf": "ENA-USD", "bybit": "ENAUSDT", "cat": "CRYPTO"},
    "WIF/USD": {"yf": "WIF-USD", "bybit": "WIFUSDT", "cat": "CRYPTO"},
    "BONK/USD": {"yf": "BONK-USD", "bybit": "BONKUSDT", "cat": "CRYPTO"},
    "FLOKI/USD": {"yf": "FLOKI-USD", "bybit": "FLOKIUSDT", "cat": "CRYPTO"},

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


# Scan/generate new signals ONLY for these (user 2026-12-15).
SIGNAL_PAIRS = ("BTC/USD", "XAU/USD")
PAIRS = {k: ALL_PAIRS[k] for k in SIGNAL_PAIRS}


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
    if price >= 0.01:
        return 6
    return 8  # PEPE/SHIB/BONK-class tiny prices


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
# PLAYLIST ENGINE (Phase 11 definitions)
# HTF swing trend (4H required, 1D must not oppose), 1H zones
# (S/R + order block + FVG, fresh first-touch, 21d expiry),
# pullback into zone + 15m candlestick confirmation within 8 bars,
# SL beyond zone/touch extreme + 0.10 ATR, TP1 2R / TP2 3R.
# Live adaptation: signal only when confirmation is on the last
# closed 15m bar; entry = last close + execution friction.
# ==========================================
def _pivots(df, k=2):
    h, l, idx = df["High"].values, df["Low"].values, df.index
    if len(df) < 2 * k + 1:
        return []
    step = idx[1] - idx[0]
    out = []
    for j in range(k, len(df) - k):
        confirm_ts = idx[j + k] + step
        if h[j] >= h[j - k:j].max() and h[j] >= h[j + 1:j + k + 1].max():
            out.append(dict(kind="high", price=float(h[j]), j=j,
                            confirm_ts=confirm_ts))
        if l[j] <= l[j - k:j].min() and l[j] <= l[j + 1:j + k + 1].min():
            out.append(dict(kind="low", price=float(l[j]), j=j,
                            confirm_ts=confirm_ts))
    out.sort(key=lambda p: p["confirm_ts"])
    return out


def _swing_trend(df_htf, now_ts):
    """Latest HH/HL (BUY) or LH/LL (SELL) swing trend confirmed by now.

    V2.7.1 fix: a mixed pivot (e.g. HH but LL in a range) no longer
    erases the trend to None. Structure trend stands until the
    opposite HH/HL or LH/LL sequence confirms, expiring if the last
    trend-confirming pivot is older than 7 days. Before this, ranging
    markets almost always read NO_HTF_TREND (BTC 200/673 and Gold
    258/673 of 30-min checks in the 14d replay to 2026-12-18), even
    with a clear last structure direction."""
    highs, lows, trend, trend_ts = [], [], None, None
    for p in _pivots(df_htf, 2):
        if p["confirm_ts"] > now_ts:
            break
        (highs if p["kind"] == "high" else lows).append(p["price"])
        if len(highs) >= 2 and len(lows) >= 2:
            if highs[-1] > highs[-2] and lows[-1] > lows[-2]:
                trend, trend_ts = "BUY", p["confirm_ts"]
            elif highs[-1] < highs[-2] and lows[-1] < lows[-2]:
                trend, trend_ts = "SELL", p["confirm_ts"]
    if trend_ts is not None and now_ts - trend_ts > pd.Timedelta(days=7):
        return None
    return trend


def _daily_bias(df_1h, now_ts):
    """User rule corrected 2026-12-13: NO 1D timeframe structure
    trend verification. Only today's daily candle colour decides:
    green (price above daily open) -> BUY small trades only,
    red (price below daily open) -> SELL only, exactly flat -> None.
    Daily candle = current UTC day from closed 1H bars (day starts
    06:00 Asia/Dhaka). Inside the day: 4H + 1H zone + 30m + 15m.
    Returns (bias|None, info dict)."""
    info = {"daily_open": None, "daily_price": None, "candle_dir": None,
            "candle_colour": None}
    if df_1h is None or len(df_1h) == 0:
        return None, info
    day_start = now_ts.normalize()
    today = df_1h[df_1h.index >= day_start]
    if len(today) == 0:
        return None, info
    d_open = float(today["Open"].iloc[0]); price = float(today["Close"].iloc[-1])
    info["daily_open"], info["daily_price"] = d_open, price
    if price > d_open:
        info["candle_dir"] = "BUY"; info["candle_colour"] = "green"
    elif price < d_open:
        info["candle_dir"] = "SELL"; info["candle_colour"] = "red"
    else:
        info["candle_colour"] = "flat"
    return info["candle_dir"], info

def _tf30_aligned(df_15m, now_ts, sign):
    """30min layer inside the day: last CLOSED 30m candle (built
    from 15m bars) must close in trade direction (green for BUY,
    red for SELL). Returns True/False, None if no closed 30m bar."""
    agg = {"Open": "first", "High": "max", "Low": "min", "Close": "last"}
    df_30m = get_closed_candles(
        df_15m.resample("30min").agg(agg).dropna(), now_ts, 30)
    if df_30m is None or len(df_30m) == 0:
        return None
    last = df_30m.iloc[-1]
    body = (float(last["Close"]) - float(last["Open"])) * sign
    return body > 0

def _build_zones(df1h):
    o, h, l, c = (df1h[x].values for x in ("Open", "High", "Low", "Close"))
    atr = df1h["ATR"].values
    idx = df1h.index
    zones = []
    pv = _pivots(df1h, 2)
    for p in pv:
        j, a = p["j"], atr[p["j"]]
        if not math.isfinite(a) or a <= 0:
            continue
        if p["kind"] == "low":
            zones.append(dict(direction="BUY", kind="SR",
                              lo=p["price"] - 0.15 * a, hi=p["price"] + 0.35 * a,
                              avail_ts=p["confirm_ts"]))
        else:
            zones.append(dict(direction="SELL", kind="SR",
                              lo=p["price"] - 0.35 * a, hi=p["price"] + 0.15 * a,
                              avail_ts=p["confirm_ts"]))
    latest = {"high": None, "low": None}
    pv_by_confirm = sorted(pv, key=lambda p: p["confirm_ts"])
    ptr = 0
    for j in range(3, len(df1h)):
        bar_close = idx[j] + pd.Timedelta(hours=1)
        while ptr < len(pv_by_confirm) and pv_by_confirm[ptr]["confirm_ts"] <= idx[j]:
            latest[pv_by_confirm[ptr]["kind"]] = pv_by_confirm[ptr]["price"]
            ptr += 1
        a = atr[j]
        if not math.isfinite(a) or a <= 0:
            continue
        if l[j] > h[j - 2] and (l[j] - h[j - 2]) >= 0.10 * a:
            zones.append(dict(direction="BUY", kind="FVG", lo=float(h[j - 2]),
                              hi=float(l[j]), avail_ts=bar_close))
        if h[j] < l[j - 2] and (l[j - 2] - h[j]) >= 0.10 * a:
            zones.append(dict(direction="SELL", kind="FVG", lo=float(h[j]),
                              hi=float(l[j - 2]), avail_ts=bar_close))
        rng = h[j] - l[j]
        if rng >= 1.0 * a:
            body = c[j] - o[j]
            if latest["high"] is not None and c[j] > latest["high"] \
                    and body >= 0.55 * rng:
                for b in range(j - 1, max(j - 4, -1), -1):
                    if c[b] < o[b]:
                        if h[b] - l[b] <= 1.2 * a:
                            zones.append(dict(direction="BUY", kind="OB",
                                              lo=float(l[b]), hi=float(h[b]),
                                              avail_ts=bar_close))
                        break
            if latest["low"] is not None and c[j] < latest["low"] \
                    and -body >= 0.55 * rng:
                for b in range(j - 1, max(j - 4, -1), -1):
                    if c[b] > o[b]:
                        if h[b] - l[b] <= 1.2 * a:
                            zones.append(dict(direction="SELL", kind="OB",
                                              lo=float(l[b]), hi=float(h[b]),
                                              avail_ts=bar_close))
                        break
    zones.sort(key=lambda z: z["avail_ts"])
    return zones


def _opposing_levels(zones, sign, entry):
    """Real opposing walls ahead of entry, nearest first.
    BUY: resistance (SELL SR pivot-high) zone near edge = lo.
    SELL: support (BUY SR pivot-low) zone near edge = hi.
    Dedup levels closer than 0.25*typical spacing handled by caller."""
    levels = []
    for zz in zones:
        if zz.get("kind") != "SR":
            continue
        if sign > 0 and zz.get("direction") == "SELL":
            edge = float(zz["lo"])
        elif sign < 0 and zz.get("direction") == "BUY":
            edge = float(zz["hi"])
        else:
            continue
        if (edge - entry) * sign > 0:
            levels.append(edge)
    levels.sort(key=lambda e: abs(e - entry))
    dedup = []
    for e in levels:
        if not dedup or abs(e - dedup[-1]) > 1e-9:
            dedup.append(e)
    return dedup


def _market_targets(zones, sign, entry, sl_dist, atr):
    """TP1/TP2 from real market levels, not forced R multiples.
    Returns (tp1, tp2, info) or (None, None, reason).
    - First opposing wall closer than MARKET_TP1_MIN_R: no room, WAIT.
    - TP1 just before first wall, TP2 just before second wall.
    - Only one wall: TP2 = far side liquidity beyond it is unknown,
      so TP2 = TP1 level extended by measured room (wall distance),
      still capped by any farther wall if present.
    - No wall within 6R (blue-sky breakout): measured-move TP1 2R /
      TP2 3R is honest because nothing blocks price."""
    levels = _opposing_levels(zones, sign, entry)
    # collapse clustered levels (<0.3 ATR apart = same wall)
    walls = []
    for e in levels:
        if not walls or abs(e - walls[-1]) >= 0.3 * atr:
            walls.append(e)
    buf = MARKET_TP_BUFFER_ATR * atr
    if not walls or abs(walls[0] - entry) > 6.0 * sl_dist:
        return (entry + sign * 2.0 * sl_dist,
                entry + sign * 3.0 * sl_dist,
                {"tp_basis": "measured_move_no_wall_within_6R",
                 "walls": walls[:3]})
    room_r = abs(walls[0] - entry) / sl_dist
    if room_r < MARKET_TP1_MIN_R:
        return None, None, {"tp_basis": "wall_too_close",
                            "room_r": round(room_r, 2), "walls": walls[:3]}
    tp1 = walls[0] - sign * buf
    if len(walls) >= 2:
        tp2 = walls[1] - sign * buf
        basis = "opposing_zones"
    else:
        tp2 = entry + sign * min(abs(walls[0] - entry) * 1.6, 4.0 * sl_dist)
        basis = "first_zone_plus_measured"
    if (tp2 - tp1) * sign < 0.4 * sl_dist:
        return None, None, {"tp_basis": "walls_too_clustered",
                            "room_r": round(room_r, 2), "walls": walls[:3]}
    return tp1, tp2, {"tp_basis": basis, "room_r": round(room_r, 2),
                      "walls": walls[:3]}


def _breakout_plan(zones, closes, sign, entry, atr, lows=None, highs=None):
    """Market-aware zone-breakout plan (V2.7).

    BUY only on fresh closed break ABOVE resistance, SELL below
    support. Entry must not be extended >1 ATR from the trigger
    (no chasing). SL beyond real invalidation: the deeper of the
    broken-zone trigger edge and the retest swing extreme (HL for
    BUY / LH for SELL since the break) + 0.15 ATR buffer. Naturally
    wide SL (>1.5 ATR) or noise-tight SL (<0.3 ATR) -> no plan.
    TP1/TP2 from _market_targets (real opposing zones)."""
    if atr <= 0 or len(closes) < 3:
        return None
    buf = 0.05 * atr
    broken_kind = "SELL" if sign > 0 else "BUY"
    cands = []
    for z in zones:
        if z.get("kind") != "SR" or z.get("direction") != broken_kind:
            continue
        trigger = z["hi"] if sign > 0 else z["lo"]
        window = closes[-(PLAYLIST_CONFIRM_WINDOW + 1):]
        was_inside = any((x <= trigger + buf) if sign > 0 else (x >= trigger - buf)
                         for x in window[:-1])
        now_out = (closes[-1] > trigger + buf) if sign > 0 else (closes[-1] < trigger - buf)
        if was_inside and now_out:
            cands.append(z)
    if not cands:
        return None
    z = max(cands, key=lambda zz: zz["hi"]) if sign > 0 else min(cands, key=lambda zz: zz["lo"])
    trigger = z["hi"] if sign > 0 else z["lo"]
    if abs(entry - trigger) > MARKET_MAX_ENTRY_EXTENSION_ATR * atr:
        return None  # extended / chasing, wait for retest
    # Retest swing extreme since break window (real invalidation)
    swing = trigger
    if sign > 0 and lows is not None and len(lows):
        swing = min(float(min(lows[-(PLAYLIST_CONFIRM_WINDOW + 1):])), trigger)
    if sign < 0 and highs is not None and len(highs):
        swing = max(float(max(highs[-(PLAYLIST_CONFIRM_WINDOW + 1):])), trigger)
    invalidation = swing
    sl = swing - sign * BREAKOUT_SL_BUFFER_ATR * atr
    sl_dist = abs(entry - sl)
    if sl_dist < PLAYLIST_SL_MIN_ATR * atr or sl_dist > PLAYLIST_SL_MAX_ATR * atr:
        return None
    tp1, tp2, tp_info = _market_targets(zones, sign, entry, sl_dist, atr)
    if tp1 is None:
        return None
    return dict(zone=z, trigger=float(trigger), sl=float(sl), tp1=float(tp1),
                tp2=float(tp2), invalidation=float(invalidation),
                zone_lo=float(z["lo"]), zone_hi=float(z["hi"]),
                tp_info=tp_info)

def _confirmation(o, h, l, c, po, pc, sign):
    rng = h - l
    if rng <= 0:
        return False
    body = (c - o) * sign
    if body <= 0:
        return False
    engulf = (c - po) * sign > 0 and (c - pc) * sign > 0 \
        and abs(c - o) >= abs(pc - po) * 0.8
    if sign > 0:
        wick = min(o, c) - l
        pin = wick >= 0.45 * rng and c >= l + 0.5 * rng
        strong = body >= 0.55 * rng and c >= l + 0.7 * rng
    else:
        wick = h - max(o, c)
        pin = wick >= 0.45 * rng and c <= h - 0.5 * rng
        strong = body >= 0.55 * rng and c <= h - 0.7 * rng
    return bool(engulf or pin or strong)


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
    """V2.4: day-candle colour direction (green BUY / red SELL only)
    decides BUY-only/SELL-only; playlist zone+confirmation entry.
    daily_trend arg (EMA50) unused. News/exposure/spread gates kept."""
    now_ts = pd.to_datetime(now_utc, utc=True, errors="coerce")
    if pd.isna(now_ts):
        now_ts = pd.Timestamp.now(tz="UTC")
    now_str = now_ts.strftime("%Y-%m-%d %H:%M UTC")
    session_name, session_ok, _ = get_forex_session_context(cfg["cat"], now_ts)
    mandatory_checks = {
        "closed_candle": False,
        "session_liquidity": bool(session_ok),
        "news_safety": not bool(high_impact_news_active),
        "exposure_limit": int(active_exposure_count or 0) < int(max_correlated_trades or 2),
        "spread_limit": float(spread_multiplier or 1.0) <= 2.2,
        "risk_reward": False,
    }

    def wait(regime, reason, score=0, strategy="Playlist Zone"):
        return {"pair": pair, "decision": "WAIT",
                "gate_status": "PLAYLIST_WAIT",
                "mandatory_checks": mandatory_checks, "regime": regime,
                "strategy": strategy, "score": score,
                "wait_reason": reason, "data_source": data_source,
                "updated_at": now_str}

    if high_impact_news_active:
        r = wait("NEWS_RISK", "High-impact news safety filter active — new entry blocked", strategy="None")
        r["decision"] = "REJECT"; r["gate_status"] = "BLOCKED_BY_MANDATORY_SAFETY"
        return r
    if not mandatory_checks["exposure_limit"]:
        return wait("EXPOSURE_LIMIT", "Correlated exposure cap reached", strategy="None")
    if not mandatory_checks["spread_limit"]:
        return wait("SPREAD_FILTER", "Spread multiplier exceeds normal limit", strategy="None")
    if not session_ok:
        return wait("ROLLOVER_PAUSED", "Daily rollover — wide spreads, trading paused", strategy="None")

    df_15m = compute_indicators(get_closed_candles(df_15m_raw, now_ts, 15))
    df_1h = compute_indicators(get_closed_candles(df_1h_raw, now_ts, 60))
    if len(df_1h) < 80 or len(df_15m) < 80:
        return wait("DATA_UNAVAILABLE", "Insufficient closed historical candles", strategy="None")
    mandatory_checks["closed_candle"] = True

    agg = {"Open": "first", "High": "max", "Low": "min", "Close": "last"}
    df_4h = get_closed_candles(df_1h.resample("4h").agg(agg).dropna(), now_ts, 240)
    trend4 = _swing_trend(df_4h, now_ts)
    # V2.2 user rule: today's daily candle colour only — green BUY
    # only, red SELL only. No 1D structure verification.
    direction, daily_info = _daily_bias(df_1h, now_ts)
    if direction is None:
        return wait("NO_DAY_CANDLE",
                    "Today's daily candle is flat / no bars today — no trade")
    if trend4 is None:
        return wait("NO_HTF_TREND", "No 4H swing trend (HH/HL or LH/LL) — no trade")
    if trend4 != direction:
        return wait("HTF_CONFLICT",
                    f"Day candle {daily_info['candle_colour']} ({direction}) but 4H swing {trend4} opposes — wait for alignment")
    sign = 1 if direction == "BUY" else -1
    trend1 = _swing_trend(df_1h, now_ts)
    if trend1 is not None and trend1 != direction:
        return wait("HTF_CONFLICT",
                    f"1H swing {trend1} opposes day-candle {direction} — wait for alignment")

    o, h, l, c = (df_15m[x].values for x in ("Open", "High", "Low", "Close"))
    atr_arr = df_15m["ATR"].values
    idx = df_15m.index
    i = len(df_15m) - 1
    atr = float(atr_arr[i])
    if not math.isfinite(atr) or atr <= 0:
        return wait("DATA_UNAVAILABLE", "ATR unavailable", strategy="None")
    atr_ma = float(df_15m["ATR_MA50"].iloc[i]) if "ATR_MA50" in df_15m else float("nan")
    if math.isfinite(atr_ma) and atr_ma > 0 and atr / atr_ma > MARKET_ATR_SPIKE_RATIO:
        return wait(f"Playlist {direction} Trend",
                    f"Volatility spike (ATR {atr/atr_ma:.1f}x normal) — wait for calm")
    tf30 = _tf30_aligned(df_15m, now_ts, sign)
    if tf30 is not True:
        return wait(f"Playlist {direction} Trend",
                    "30min candle not aligned with day-candle direction — wait")
    # Bot scans every 30m, so a confirmation on either of the last
    # 3 closed 15m bars counts (otherwise half of them are missed).
    if not any(_confirmation(o[j], h[j], l[j], c[j], o[j - 1], c[j - 1], sign)
               for j in range(max(1, i - 2), i + 1)):
        return wait(f"Playlist {direction} Trend",
                    "No 15m candlestick confirmation on last closed candle")

    # Live-chart zone plan first: breakout above resistance (BUY) /
    # below support (SELL), TP1 nearer, TP2 farther, invalid inside.
    all_zones = [zz for zz in _build_zones(df_1h)
                 if now_ts - zz["avail_ts"] <= pd.Timedelta(days=PLAYLIST_ZONE_EXPIRY_DAYS)]
    _ref = float(c[i])
    _fric = get_execution_friction(pair, cfg["cat"], _ref, spread_multiplier)
    breakout = _breakout_plan(all_zones, c, sign,
                              _ref + sign * _fric["total_entry_cost"], atr,
                              lows=l, highs=h)
    # Find fresh zone touched within confirm window, approached from
    # outside, not invalidated, no earlier touch in available window.
    best = None
    for z in (all_zones if breakout is None else []):
        if z["direction"] != direction:
            continue
        if now_ts - z["avail_ts"] > pd.Timedelta(days=PLAYLIST_ZONE_EXPIRY_DAYS):
            continue
        touch_i = None
        for t in range(max(1, i - PLAYLIST_CONFIRM_WINDOW), i + 1):
            approached = (c[t - 1] > z["hi"]) if sign > 0 else (c[t - 1] < z["lo"])
            touched = (l[t] <= z["hi"] and h[t] >= z["lo"])
            if approached and touched:
                touch_i = t
                break
        if touch_i is None:
            continue
        # fresh: no touch before touch_i in available 15m data
        fresh = True
        for t in range(1, touch_i):
            if idx[t] + pd.Timedelta(minutes=15) <= z["avail_ts"]:
                continue
            if l[t] <= z["hi"] and h[t] >= z["lo"]:
                fresh = False
                break
        if not fresh:
            continue
        # invalidation: strong close through far edge after touch
        invalid = any((c[t] < z["lo"] - 0.20 * atr_arr[t]) if sign > 0
                      else (c[t] > z["hi"] + 0.20 * atr_arr[t])
                      for t in range(touch_i, i + 1)
                      if math.isfinite(atr_arr[t]))
        if invalid:
            continue
        extreme = float(l[touch_i:i + 1].min()) if sign > 0 \
            else float(h[touch_i:i + 1].max())
        sweep = any((l[t] < z["lo"] and c[t] > z["lo"]) if sign > 0
                    else (h[t] > z["hi"] and c[t] < z["hi"])
                    for t in range(touch_i, i + 1))
        cand = dict(zone=z, touch_i=touch_i, extreme=extreme, sweep=sweep)
        if best is None or touch_i > best["touch_i"]:
            best = cand
    if best is None and breakout is None:
        return wait(f"Playlist {direction} Trend",
                    "Confirmation present but no zone breakout / fresh 1H zone touch within 8 bars")

    if breakout is not None:
        z = breakout["zone"]
        best = dict(zone=z, touch_i=i, extreme=breakout["sl"], sweep=False)
    else:
        z = best["zone"]
    ref_close = float(c[i])
    friction = get_execution_friction(pair, cfg["cat"], ref_close, spread_multiplier)
    entry = ref_close + sign * friction["total_entry_cost"]
    sl = breakout["sl"] if breakout is not None else best["extreme"] - sign * 0.10 * atr
    sl_dist = abs(entry - sl)
    if (entry - sl) * sign <= 0 or sl_dist < PLAYLIST_SL_MIN_ATR * atr:
        return wait(f"Playlist {direction} Trend",
                    f"SL too close ({sl_dist / atr:.2f} ATR < {PLAYLIST_SL_MIN_ATR}) — inside noise")
    if sl_dist > PLAYLIST_SL_MAX_ATR * atr:
        return wait(f"Playlist {direction} Trend",
                    f"SL too far ({sl_dist / atr:.2f} ATR > {PLAYLIST_SL_MAX_ATR}) — playlist: small SL only")
    if breakout is not None:
        tp1, tp2 = breakout["tp1"], breakout["tp2"]
        tp_info = breakout.get("tp_info", {})
    else:
        tp1, tp2, tp_info = _market_targets(all_zones, sign, entry, sl_dist, atr)
        if tp1 is None:
            return wait(f"Playlist {direction} Trend",
                        f"Opposing zone too close (room {tp_info.get('room_r')}R) — "
                        "no room to TP, wait for better location")
    # Hard guard: TP1 room at least MARKET_TP1_MIN_R vs real SL, and
    # TP2 beyond TP1. Never SL >= TP, never TP through a wall.
    if abs(tp1 - entry) < MARKET_TP1_MIN_R * sl_dist - 1e-9 \
            or (tp2 - tp1) * sign <= 0:
        return wait(f"Playlist {direction} Trend",
                    f"TP room too small vs SL (TP1 {abs(tp1-entry)/sl_dist:.2f}R) — wait")
    mandatory_checks["risk_reward"] = True

    decimals = get_decimals(ref_close)
    score = 74
    confirmations = [f"Day candle {daily_info['candle_colour']} today — {direction} only",
                     f"4H swing trend {direction} (HH/HL)" if sign > 0
                     else f"4H swing trend {direction} (LH/LL)",
                     (f"Breakout {'above resistance' if sign > 0 else 'below support'} zone + 30m aligned + 15m confirmation"
                      if breakout is not None else
                      f"Fresh 1H {z['kind']} zone touch + 30m aligned + 15m confirmation")]
    if best["sweep"]:
        score += 8
        confirmations.append("Liquidity sweep + reclaim at zone")
    if z["kind"] in ("OB", "FVG"):
        score += 5
    score = min(score, 95)
    strategy_name = "Zone Breakout" if breakout is not None else f"Playlist {z['kind']} Zone"
    regime = f"Playlist {direction} Trend"
    trigger_ts = idx[i]
    return {
        "engine_version": ENGINE_VERSION,
        "pair": pair, "category": cfg["cat"], "timeframe": "15M",
        "type": direction, "decision": direction,
        "setup_tier": "STRONG_SETUP" if score >= 85 else "VALID_SETUP",
        "wait_reason": "", "strategy": strategy_name, "regime": regime,
        "score": score, "confidence": score,
        "evidence_breakdown": {"daily_bias": direction, "daily_candle": daily_info["candle_dir"], "candle_colour": daily_info["candle_colour"], "htf_trend": trend4, "tf30_aligned": True,
                               "zone_kind": z["kind"], "sweep": best["sweep"], "tp_info": tp_info, "trend_1h": trend1,
                               "zone_plan": ({"type": "breakout", "zone_lo": round(breakout["zone_lo"], decimals), "zone_hi": round(breakout["zone_hi"], decimals), "trigger": round(breakout["trigger"], decimals), "tp1": round(tp1, decimals), "tp2": round(tp2, decimals), "invalidation_inside_zone": round(breakout["invalidation"], decimals)} if breakout is not None else {"type": "zone_touch", "zone_lo": round(float(z["lo"]), decimals), "zone_hi": round(float(z["hi"]), decimals), "tp1": round(tp1, decimals), "tp2": round(tp2, decimals)})},
        "mandatory_checks": mandatory_checks,
        "htf_liquidity_map": build_htf_liquidity_map(df_1h, df_4h),
        "ref_close": round(ref_close, decimals),
        "entry": round(entry, decimals), "sl": round(sl, decimals),
        "pips_sl": round(sl_dist, decimals),
        "tp1": round(tp1, decimals),
        "pips_tp1": round(abs(tp1 - entry), decimals),
        "tp2": round(tp2, decimals),
        "pips_tp2": round(abs(tp2 - entry), decimals),
        "rr_ratio": f"1:{abs(tp1 - entry) / sl_dist:.2g}",
        "atr_closed": round(atr, decimals),
        "entry_extension_atr": round(abs(ref_close - (z["lo"] + z["hi"]) / 2) / atr, 2),
        "execution_cost_model": friction["label"],
        "reason": f"[{regime} • {strategy_name}] " + " + ".join(confirmations[:3]),
        "confirmations": confirmations,
        "conflicts": ["No major conflicting factors"],
        "invalidation_price": round(breakout["invalidation"], decimals) if breakout is not None else round(sl, decimals),
        "invalidation_reason": ("Close back inside broken zone invalidates breakout setup" if breakout is not None else "Close beyond zone extreme invalidates playlist setup"),
        "data_source": data_source, "session": session_name,
        "signal_candle_time": trigger_ts.strftime("%Y-%m-%d %H:%M UTC"),
        "signal_candle_unix": int(trigger_ts.timestamp()),
        "signal_candle_ohlc": {
            "open": round(float(o[i]), decimals), "high": round(float(h[i]), decimals),
            "low": round(float(l[i]), decimals), "close": round(float(c[i]), decimals)},
        "recent_15_candles": [
            {"time": ts.strftime("%Y-%m-%d %H:%M"),
             "o": round(float(r["Open"]), decimals), "h": round(float(r["High"]), decimals),
             "l": round(float(r["Low"]), decimals), "c": round(float(r["Close"]), decimals)}
            for ts, r in df_15m.iloc[-15:].iterrows()],
        "candles": [
            {"t": int(ts.timestamp()),
             "o": round(float(r["Open"]), decimals), "h": round(float(r["High"]), decimals),
             "l": round(float(r["Low"]), decimals), "c": round(float(r["Close"]), decimals)}
            for ts, r in df_15m.iloc[-35:].iterrows()],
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
        # No fresh candles (weekend-frozen forex / feed gap) must not strand
        # a trade past its deadline: expiry/time-exit still fire on the clock,
        # priced at the last known close.
        now_ts0 = pd.to_datetime(now_utc, utc=True, errors="coerce")
        if pd.isna(now_ts0):
            now_ts0 = pd.Timestamp.now(tz="UTC")
        created_ts0 = pd.to_datetime(trade.get("created_at"), utc=True, errors="coerce")
        if not pd.isna(created_ts0):
            entry0 = float(trade.get("entry") or 0.0)
            sl0 = float(trade.get("sl") or 0.0)
            direction0 = str(trade.get("direction") or trade.get("type") or "BUY").upper()
            last_price = entry0
            candles0 = trade.get("candles") or []
            if candles0:
                last_price = float(candles0[-1].get("c") or entry0)
            elif trade.get("ref_close"):
                last_price = float(trade["ref_close"])
            if not trade.get("entry_filled") and now_ts0 >= created_ts0 + pd.Timedelta(hours=UNFILLED_EXPIRY_HOURS):
                return {
                    "decision": "EXPIRED", "status": "EXPIRED", "outcome_type": "EXPIRED",
                    "unrealized_r": 0.0, "mfe_r": 0.0, "mae_r": 0.0, "entry_filled": False,
                    "reasons": [f"Entry not triggered within {UNFILLED_EXPIRY_HOURS}h window (no fresh candle data)"],
                }
            if trade.get("entry_filled") and now_ts0 >= created_ts0 + pd.Timedelta(hours=ACTIVE_HORIZON_HOURS):
                return {
                    "decision": "TIME_EXIT_RECOMMENDED", "status": "TIME_EXIT_RECOMMENDED",
                    "outcome_type": "TIMEOUT",
                    "unrealized_r": _compute_r_multiple(direction0, entry0, sl0, last_price),
                    "exit_price": last_price,
                    "mfe_r": float(trade.get("mfe_r", 0.0) or 0.0),
                    "mae_r": float(trade.get("mae_r", 0.0) or 0.0),
                    "entry_filled": True,
                    "reasons": [f"{ACTIVE_HORIZON_HOURS}h active horizon reached without TP/SL hit (TIMEOUT, weekend/feed-frozen price)"],
                }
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
        "reasons": [f"Trade structure intact within {ACTIVE_HORIZON_HOURS}h horizon"],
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
