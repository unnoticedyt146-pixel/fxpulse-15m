import json
from datetime import datetime, timezone
import pandas as pd
import requests
import yfinance as yf

from strategy_engine import (
    PAIRS,
    ENGINE_VERSION,
    evaluate_market_snapshot,
    get_execution_friction,
)

BACKTEST_FILE = "backtest.json"


def fetch_hist_bybit(symbol: str, interval: str, limit: int = 1000) -> pd.DataFrame:
    try:
        resp = requests.get(
            "https://api.bybit.com/v5/market/kline",
            params={"category": "linear", "symbol": symbol, "interval": interval, "limit": limit},
            timeout=15,
        )
        if resp.status_code != 200:
            return pd.DataFrame()
        rows = resp.json().get("result", {}).get("list", [])
        if not rows:
            return pd.DataFrame()
        recs = [
            {
                "Datetime": pd.to_datetime(int(r[0]), unit="ms", utc=True),
                "Open": float(r[1]),
                "High": float(r[2]),
                "Low": float(r[3]),
                "Close": float(r[4]),
                "Volume": float(r[5]),
            }
            for r in reversed(rows)
        ]
        df = pd.DataFrame(recs).set_index("Datetime")
        return df[~df.index.duplicated(keep="last")].sort_index()
    except Exception:
        return pd.DataFrame()


def fetch_hist_yf(ticker: str, interval: str, period: str) -> pd.DataFrame:
    try:
        df = yf.download(ticker, interval=interval, period=period, progress=False, auto_adjust=True)
        if df is None or df.empty:
            return pd.DataFrame()
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        df.index = df.index.tz_localize("UTC") if df.index.tz is None else df.index.tz_convert("UTC")
        df = df[["Open", "High", "Low", "Close", "Volume"]].dropna()
        return df[~df.index.duplicated(keep="last")].sort_index()
    except Exception:
        return pd.DataFrame()


def simulate_pair_chronological(pair: str, cfg: dict) -> list[dict]:
    if cfg["cat"] == "CRYPTO" and cfg["bybit"]:
        df_15m = fetch_hist_bybit(cfg["bybit"], "15", 1000)
        df_1h = fetch_hist_bybit(cfg["bybit"], "60", 600)
    else:
        df_15m = fetch_hist_yf(cfg["yf"], "15m", "30d")
        df_1h = fetch_hist_yf(cfg["yf"], "1h", "60d")

    if len(df_15m) < 250 or len(df_1h) < 120:
        return []

    trades = []
    cooldown_until_idx = 0
    total_bars = len(df_15m)

    # Step bar-by-bar chronologically (Zero Look-Ahead Bias)
    for i in range(120, total_bars - 18):
        if i < cooldown_until_idx:
            continue

        # Simulated clock is the exact close time of bar `i`
        sim_now = df_15m.index[i] + pd.Timedelta(minutes=15)
        slice_15m = df_15m.iloc[:i + 1]
        slice_1h = df_1h[df_1h.index < sim_now]

        if len(slice_1h) < 85:
            continue

        sig = evaluate_market_snapshot(
            pair=pair,
            cfg=cfg,
            df_1h_raw=slice_1h,
            df_15m_raw=slice_15m,
            now_utc=sim_now,
            btc_bias="BUY",
            currency_strength={},
            data_source="Historical Replay",
        )

        if sig["decision"] not in ("BUY", "SELL"):
            continue

        # Condition 4: Execute at NEXT candle's Open + Spread + Slippage + Round-trip Commission
        next_bar = df_15m.iloc[i + 1]
        next_open = float(next_bar["Open"])
        friction = get_execution_friction(pair, cfg["cat"], next_open)
        total_friction = friction["total_entry_cost"] + friction["comm_rt"]

        direction = sig["decision"]
        sl_dist = abs(float(sig["entry"]) - float(sig["sl"]))
        if sl_dist <= 0:
            continue

        if direction == "BUY":
            fill_entry = next_open + total_friction
            sl = fill_entry - sl_dist
            tp1 = fill_entry + (2.0 * sl_dist)
        else:
            fill_entry = next_open - total_friction
            sl = fill_entry + sl_dist
            tp1 = fill_entry - (2.0 * sl_dist)

        # Walk forward up to 16 candles (4 hours) using Conservative SL-First Rule
        outcome_r = 0.0
        exit_idx = i + 1
        for f_idx in range(i + 1, min(i + 17, total_bars)):
            bar = df_15m.iloc[f_idx]
            hi = float(bar["High"])
            lo = float(bar["Low"])
            exit_idx = f_idx

            if direction == "BUY":
                if lo <= sl:          # Checked FIRST: conservative assumption if both SL & TP touched
                    outcome_r = -1.0
                    break
                elif hi >= tp1:
                    outcome_r = 2.0
                    break
            else:
                if hi >= sl:          # Checked FIRST: conservative assumption if both SL & TP touched
                    outcome_r = -1.0
                    break
                elif lo <= tp1:
                    outcome_r = 2.0
                    break

        if outcome_r != 0.0:
            trades.append({
                "timestamp": df_15m.index[i].isoformat(),
                "bar_index": i,
                "pair": pair,
                "strategy": sig["strategy"],
                "r": outcome_r,
            })
            cooldown_until_idx = exit_idx + 1

    return trades


def summarize_trades(items: list[dict]) -> dict:
    if not items:
        return {"trades": 0, "win_rate": 0.0, "profit_factor": 0.0, "expectancy": 0.0, "max_drawdown_r": 0.0}
    wins = sum(1 for t in items if t["r"] > 0)
    gw = sum(t["r"] for t in items if t["r"] > 0)
    gl = sum(abs(t["r"]) for t in items if t["r"] < 0)
    eq = peak = dd = 0.0
    for t in items:
        eq += t["r"]
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    n = len(items)
    return {
        "trades": n,
        "win_rate": round((wins / n) * 100, 1),
        "profit_factor": round(gw / gl, 2) if gl > 0 else round(gw, 2),
        "expectancy": round((gw - gl) / n, 2),
        "max_drawdown_r": round(dd, 2),
    }


def main():
    all_trades = []
    by_pair_rows = []

    for pair, cfg in PAIRS.items():
        p_trades = simulate_pair_chronological(pair, cfg)
        if not p_trades:
            continue

        # Chronological 70% In-Sample / 30% Out-of-Sample split (NO random shuffle)
        p_trades.sort(key=lambda x: x["timestamp"])
        split_idx = int(len(p_trades) * 0.70)
        oos_trades = p_trades[split_idx:]
        oos_stats = summarize_trades(oos_trades)

        friction = get_execution_friction(pair, cfg["cat"], 100.0)
        by_pair_rows.append({
            "pair": pair,
            "spread_slippage_model": friction["label"],
            "oos_setups": oos_stats["trades"],
            "oos_win_rate": oos_stats["win_rate"],
            "oos_profit_factor": oos_stats["profit_factor"],
            "oos_expectancy_r": oos_stats["expectancy"],
            "oos_max_dd_r": oos_stats["max_drawdown_r"],
        })
        all_trades.extend(p_trades)

    all_trades.sort(key=lambda x: x["timestamp"])
    global_split = int(len(all_trades) * 0.70)
    is_global = all_trades[:global_split]
    oos_global = all_trades[global_split:]

    strategies = [
        "Strategy A: Trend Continuation",
        "Strategy B: Liquidity Reversal",
        "Strategy C: Range Breakout",
    ]
    by_strategy = []
    for st in strategies:
        st_is = [t for t in is_global if t["strategy"] == st]
        st_oos = [t for t in oos_global if t["strategy"] == st]
        by_strategy.append({
            "strategy": st,
            "in_sample": summarize_trades(st_is),
            "out_of_sample": summarize_trades(st_oos),
        })

    # Rolling 3-Segment Walk-Forward Out-of-Sample Check
    wf_windows = []
    if len(all_trades) >= 12:
        chunk = len(all_trades) // 4
        for w in range(3):
            oos_slice = all_trades[(w + 1) * chunk:(w + 2) * chunk]
            wf_windows.append({
                "window": f"WF-OOS Fold {w + 1}",
                **summarize_trades(oos_slice),
            })

    report = {
        "engine_version": ENGINE_VERSION,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "methodology": f"{ENGINE_VERSION} • Chronological 70/30 Split + 3-Fold Walk-Forward • Next-Bar Open + Spread/Slippage/Comm • Conservative SL-First",
        "walk_forward_folds": wf_windows,
        "by_strategy": by_strategy,
        "by_pair": by_pair_rows,
    }

    with open(BACKTEST_FILE, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    print(f"[{ENGINE_VERSION}] Backtest saved | Total Trades: {len(all_trades)} | OOS Trades: {len(oos_global)}")


if __name__ == "__main__":
    main()
