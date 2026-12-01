import json
import math
from datetime import datetime, timezone
import requests
import pandas as pd
import yfinance as yf

OUTPUT_FILE = "backtest.json"

# Realistic average spread + slippage in price units per pair
PAIRS = {
    # Crypto
    "BTC/USD": {"yf": "BTC-USD",  "bybit": "BTCUSDT",  "cat": "CRYPTO",         "cost": 18.0},
    "ETH/USD": {"yf": "ETH-USD",  "bybit": "ETHUSDT",  "cat": "CRYPTO",         "cost": 1.20},
    "SOL/USD": {"yf": "SOL-USD",  "bybit": "SOLUSDT",  "cat": "CRYPTO",         "cost": 0.08},
    "XRP/USD": {"yf": "XRP-USD",  "bybit": "XRPUSDT",  "cat": "CRYPTO",         "cost": 0.0008},
    "BNB/USD": {"yf": "BNB-USD",  "bybit": "BNBUSDT",  "cat": "CRYPTO",         "cost": 0.35},

    # Metals & Indices
    "XAU/USD": {"yf": "GC=F",     "bybit": None,       "cat": "METALS_INDICES", "cost": 0.35},
    "XAG/USD": {"yf": "SI=F",     "bybit": None,       "cat": "METALS_INDICES", "cost": 0.03},
    "NAS100":  {"yf": "^NDX",     "bybit": None,       "cat": "METALS_INDICES", "cost": 2.50},
    "US30":    {"yf": "^DJI",     "bybit": None,       "cat": "METALS_INDICES", "cost": 4.00},

    # Forex
    "EUR/USD": {"yf": "EURUSD=X", "bybit": None,       "cat": "FOREX",          "cost": 0.00014},
    "GBP/USD": {"yf": "GBPUSD=X", "bybit": None,       "cat": "FOREX",          "cost": 0.00018},
    "USD/JPY": {"yf": "USDJPY=X", "bybit": None,       "cat": "FOREX",          "cost": 0.016},
    "AUD/USD": {"yf": "AUDUSD=X", "bybit": None,       "cat": "FOREX",          "cost": 0.00016},
    "USD/CAD": {"yf": "USDCAD=X", "bybit": None,       "cat": "FOREX",          "cost": 0.00018},
    "GBP/JPY": {"yf": "GBPJPY=X", "bybit": None,       "cat": "FOREX",          "cost": 0.028},
    "EUR/JPY": {"yf": "EURJPY=X", "bybit": None,       "cat": "FOREX",          "cost": 0.022},
    "USD/CHF": {"yf": "USDCHF=X", "bybit": None,       "cat": "FOREX",          "cost": 0.00018},
    "NZD/USD": {"yf": "NZDUSD=X", "bybit": None,       "cat": "FOREX",          "cost": 0.00020},
    "EUR/GBP": {"yf": "EURGBP=X", "bybit": None,       "cat": "FOREX",          "cost": 0.00016},
    "AUD/JPY": {"yf": "AUDJPY=X", "bybit": None,       "cat": "FOREX",          "cost": 0.022},
}


def fetch_deep_history(cfg: dict) -> pd.DataFrame:
    """Fetches up to 2 years of 1H OHLCV data for out-of-sample backtesting."""
    if cfg["cat"] == "CRYPTO" and cfg["bybit"]:
        all_rows = []
        end_ms = None
        for _ in range(4):  # Up to 4,000 hourly bars (~166 days of 24/7 crypto)
            params = {"category": "linear", "symbol": cfg["bybit"], "interval": "60", "limit": 1000}
            if end_ms:
                params["end"] = end_ms
            try:
                resp = requests.get("https://api.bybit.com/v5/market/kline", params=params, timeout=15)
                rows = resp.json().get("result", {}).get("list", [])
                if not rows:
                    break
                all_rows.extend(rows)
                end_ms = int(rows[-1][0]) - 1
            except Exception:
                break
        if all_rows:
            records = []
            for r in all_rows:
                records.append({
                    "Datetime": pd.to_datetime(int(r[0]), unit="ms", utc=True),
                    "Open": float(r[1]),
                    "High": float(r[2]),
                    "Low": float(r[3]),
                    "Close": float(r[4]),
                    "Volume": float(r[5]),
                })
            df = pd.DataFrame(records).drop_duplicates(subset=["Datetime"]).set_index("Datetime").sort_index()
            return df[(df["Open"] > 0) & (df["High"] >= df["Low"])]

    try:
        df = yf.download(cfg["yf"], interval="1h", period="730d", progress=False, auto_adjust=True)
        if df is None or df.empty:
            return pd.DataFrame()
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        df = df[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Open", "High", "Low", "Close"])
        df = df[~df.index.duplicated(keep="last")].sort_index()
        return df[(df["Open"] > 0) & (df["High"] >= df["Low"])]
    except Exception as e:
        print(f"History fetch error ({cfg['yf']}): {e}")
        return pd.DataFrame()


def add_causal_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Strictly causal (backward-looking) indicators — zero future-data leakage."""
    df = df.copy()
    df["EMA20"] = df["Close"].ewm(span=20, adjust=False).mean()
    df["EMA50"] = df["Close"].ewm(span=50, adjust=False).mean()
    df["EMA200"] = df["Close"].ewm(span=200, adjust=False).mean()

    prev_c = df["Close"].shift(1)
    tr = pd.concat([
        df["High"] - df["Low"],
        (df["High"] - prev_c).abs(),
        (df["Low"] - prev_c).abs(),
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
    df["MACD_HIST"] = (ema12 - ema26) - (ema12 - ema26).ewm(span=9, adjust=False).mean()

    bb_mid = df["Close"].rolling(20).mean()
    bb_std = df["Close"].rolling(20).std()
    df["BB_WIDTH"] = (4 * bb_std) / bb_mid.replace(0, 1e-9)

    up_m = df["High"].diff()
    dn_m = -df["Low"].diff()
    p_dm = up_m.where((up_m > dn_m) & (up_m > 0), 0.0)
    m_dm = dn_m.where((dn_m > up_m) & (dn_m > 0), 0.0)
    atr_s = tr.ewm(alpha=1 / 14, adjust=False).mean().replace(0, 1e-9)
    p_di = 100 * (p_dm.ewm(alpha=1 / 14, adjust=False).mean() / atr_s)
    m_di = 100 * (m_dm.ewm(alpha=1 / 14, adjust=False).mean() / atr_s)
    dx = 100 * (p_di - m_di).abs() / (p_di + m_di).replace(0, 1e-9)
    df["ADX"] = dx.ewm(alpha=1 / 14, adjust=False).mean()

    df["BOX_HIGH"] = df["High"].rolling(20).max().shift(1)
    df["BOX_LOW"] = df["Low"].rolling(20).min().shift(1)
    df["SWING_HIGH_36"] = df["High"].rolling(26).max().shift(10)
    df["SWING_LOW_36"] = df["Low"].rolling(26).min().shift(10)
    df["RECENT_HIGH_10"] = df["High"].rolling(10).max()
    df["RECENT_LOW_10"] = df["Low"].rolling(10).min()
    return df


def simulate_pair_trades(pair: str, cfg: dict, df: pd.DataFrame) -> list:
    trades = []
    n = len(df)
    if n < 260:
        return trades

    split_idx = int(n * 0.70)  # 70% In-Sample, 30% Out-of-Sample Walk-Forward
    cost = cfg["cost"]
    i = 210

    while i < n - 25:
        row = df.iloc[i]
        prev = df.iloc[i - 1]
        atr = float(row["ATR"])
        atr_ma = float(row["ATR_MA50"])
        adx = float(row["ADX"])
        if math.isnan(atr) or atr <= 0 or math.isnan(atr_ma) or atr_ma <= 0 or math.isnan(adx):
            i += 1
            continue

        atr_ratio = atr / atr_ma
        close = float(row["Close"])
        ema20 = float(row["EMA20"])
        ema50 = float(row["EMA50"])
        ema200 = float(row["EMA200"])
        rsi = float(row["RSI"])
        macd_h = float(row["MACD_HIST"])
        macd_p = float(prev["MACD_HIST"])

        strategy = None
        direction = None
        sl_dist = 0.0

        # 1. Strategy C: Range Breakout
        box_hi = float(row["BOX_HIGH"])
        box_lo = float(row["BOX_LOW"])
        body = abs(close - float(row["Open"]))
        rng = max(float(row["High"] - row["Low"]), 1e-9)
        if atr_ratio >= 1.15 and (body / rng) >= 0.55:
            if close > box_hi and close > ema50 and rsi < 74:
                strategy = "Strategy C: Range Breakout"
                direction = "BUY"
                sl_dist = max(close - box_hi + 0.8 * atr, 1.5 * atr)
            elif close < box_lo and close < ema50 and rsi > 26:
                strategy = "Strategy C: Range Breakout"
                direction = "SELL"
                sl_dist = max(box_lo - close + 0.8 * atr, 1.5 * atr)

        # 2. Strategy A: Trend Continuation
        if not direction and adx >= 22.0 and 0.65 <= atr_ratio <= 2.1:
            if close > ema20 > ema50 > ema200 and abs(close - ema20) <= 1.25 * atr and 42 <= rsi <= 68 and macd_h >= macd_p:
                strategy = "Strategy A: Trend Continuation"
                direction = "BUY"
                sl_dist = max(close - float(row["RECENT_LOW_10"]) + 0.45 * atr, 1.4 * atr)
            elif close < ema20 < ema50 < ema200 and abs(close - ema20) <= 1.25 * atr and 32 <= rsi <= 58 and macd_h <= macd_p:
                strategy = "Strategy A: Trend Continuation"
                direction = "SELL"
                sl_dist = max(float(row["RECENT_HIGH_10"]) - close + 0.45 * atr, 1.4 * atr)

        # 3. Strategy B: Liquidity Reversal
        if not direction and adx < 21.5 and 0.65 <= atr_ratio <= 1.8:
            sw_lo = float(row["SWING_LOW_36"])
            sw_hi = float(row["SWING_HIGH_36"])
            rec_lo = float(row["RECENT_LOW_10"])
            rec_hi = float(row["RECENT_HIGH_10"])
            if rec_lo <= sw_lo + 0.25 * atr and close > sw_lo and close > float(row["Open"]) and rsi <= 46 and macd_h > macd_p:
                strategy = "Strategy B: Liquidity Reversal"
                direction = "BUY"
                sl_dist = max(close - rec_lo + 0.5 * atr, 1.4 * atr)
            elif rec_hi >= sw_hi - 0.25 * atr and close < sw_hi and close < float(row["Open"]) and rsi >= 54 and macd_h < macd_p:
                strategy = "Strategy B: Liquidity Reversal"
                direction = "SELL"
                sl_dist = max(rec_hi - close + 0.5 * atr, 1.4 * atr)

        if not direction or sl_dist <= cost * 2:
            i += 1
            continue

        # Execute on NEXT bar Open (zero look-ahead bias) with spread + slippage
        next_open = float(df["Open"].iloc[i + 1])
        if direction == "BUY":
            entry = next_open + cost
            sl = entry - sl_dist
            tp = entry + 2.0 * sl_dist  # 1:2 R:R
        else:
            entry = next_open - cost
            sl = entry + sl_dist
            tp = entry - 2.0 * sl_dist  # 1:2 R:R

        # Simulate forward up to 24 bars (conservative SL-first check if both hit)
        r_result = None
        for j in range(i + 1, min(i + 25, n)):
            hi = float(df["High"].iloc[j])
            lo = float(df["Low"].iloc[j])
            if direction == "BUY":
                if lo <= sl:
                    r_result = -1.0
                    break
                if hi >= tp:
                    r_result = round((tp - entry - cost) / sl_dist, 2)
                    break
            else:
                if hi >= sl:
                    r_result = -1.0
                    break
                if lo <= tp:
                    r_result = round((entry - tp - cost) / sl_dist, 2)
                    break

        if r_result is not None:
            trades.append({
                "pair": pair,
                "category": cfg["cat"],
                "strategy": strategy,
                "sample": "OUT_OF_SAMPLE" if i >= split_idx else "IN_SAMPLE",
                "r_multiple": r_result,
            })
            i += 6  # Cooldown bars to avoid overlapping correlated entries
        else:
            i += 1

    return trades


def summarize_trades(trades: list) -> dict:
    if not trades:
        return {
            "trades": 0,
            "win_rate": 0.0,
            "profit_factor": 0.0,
            "avg_r": 0.0,
            "expectancy": 0.0,
            "max_drawdown_r": 0.0,
            "max_consec_wins": 0,
            "max_consec_losses": 0,
        }

    wins = 0
    gross_win = 0.0
    gross_loss = 0.0
    eq = 0.0
    peak = 0.0
    max_dd = 0.0
    cw = cl = max_cw = max_cl = 0

    for t in trades:
        r = float(t["r_multiple"])
        if r > 0:
            wins += 1
            gross_win += r
            cw += 1
            cl = 0
            max_cw = max(max_cw, cw)
        else:
            gross_loss += abs(r)
            cl += 1
            cw = 0
            max_cl = max(max_cl, cl)
        eq += r
        peak = max(peak, eq)
        max_dd = max(max_dd, peak - eq)

    total = len(trades)
    pf = round(gross_win / gross_loss, 2) if gross_loss > 0 else round(gross_win, 2)
    avg_r = round((gross_win - gross_loss) / total, 2)
    return {
        "trades": total,
        "win_rate": round((wins / total) * 100, 1),
        "profit_factor": pf,
        "avg_r": avg_r,
        "expectancy": avg_r,
        "max_drawdown_r": round(max_dd, 2),
        "max_consec_wins": max_cw,
        "max_consec_losses": max_cl,
    }


def main():
    all_trades = []
    pair_reports = []

    for pair, cfg in PAIRS.items():
        df = fetch_deep_history(cfg)
        if df.empty:
            continue
        df = add_causal_indicators(df)
        p_trades = simulate_pair_trades(pair, cfg, df)
        all_trades.extend(p_trades)

        oos_p = [t for t in p_trades if t["sample"] == "OUT_OF_SAMPLE"]
        summary_all = summarize_trades(p_trades)
        summary_oos = summarize_trades(oos_p)
        pair_reports.append({
            "pair": pair,
            "category": cfg["cat"],
            "spread_slippage_model": cfg["cost"],
            "total_setups": summary_all["trades"],
            "oos_setups": summary_oos["trades"],
            "oos_win_rate": summary_oos["win_rate"],
            "oos_profit_factor": summary_oos["profit_factor"],
            "oos_expectancy_r": summary_oos["expectancy"],
            "oos_max_dd_r": summary_oos["max_drawdown_r"],
        })

    strategies = [
        "Strategy A: Trend Continuation",
        "Strategy B: Liquidity Reversal",
        "Strategy C: Range Breakout",
    ]
    strategy_reports = []
    for st in strategies:
        st_all = [t for t in all_trades if t["strategy"] == st]
        st_is = [t for t in st_all if t["sample"] == "IN_SAMPLE"]
        st_oos = [t for t in st_all if t["sample"] == "OUT_OF_SAMPLE"]
        strategy_reports.append({
            "strategy": st,
            "in_sample": summarize_trades(st_is),
            "out_of_sample": summarize_trades(st_oos),
            "combined": summarize_trades(st_all),
        })

    report = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "methodology": "70% In-Sample / 30% Out-of-Sample Walk-Forward • Next-Bar Open Execution • Spread & Slippage Included • 1:2 R:R",
        "overall_in_sample": summarize_trades([t for t in all_trades if t["sample"] == "IN_SAMPLE"]),
        "overall_out_of_sample": summarize_trades([t for t in all_trades if t["sample"] == "OUT_OF_SAMPLE"]),
        "by_strategy": strategy_reports,
        "by_pair": pair_reports,
    }

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    print(
        f"Backtest complete | Total Setups: {len(all_trades)} | "
        f"OOS Win Rate: {report['overall_out_of_sample']['win_rate']}% | "
        f"OOS PF: {report['overall_out_of_sample']['profit_factor']}"
    )


if __name__ == "__main__":
    main()
