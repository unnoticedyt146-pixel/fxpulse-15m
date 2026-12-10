import json
from datetime import datetime, timezone
import pandas as pd
import requests
import yfinance as yf

from strategy_engine import (
    PAIRS,
    ENGINE_VERSION,
    EXIT_ENGINE_VERSION,
    UNFILLED_EXPIRY_HOURS,
    ACTIVE_HORIZON_HOURS,
    evaluate_market_snapshot,
    evaluate_trade_exit,
    evaluate_post_exit_missed_tp,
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


def daily_trend_at(df_1h: pd.DataFrame, sim_now) -> str | None:
    """1D trend from the 1h frame, exactly as Phase 2 validated it:
    daily bars resampled from 1h, trend = daily Close vs daily EMA50,
    using the last COMPLETED daily bar (date < sim_now's date).
    Returns "BUY"/"SELL"/None (None = not enough daily history)."""
    try:
        daily = df_1h.resample("D").agg(
            {"Open": "first", "High": "max", "Low": "min", "Close": "last",
             "Volume": "sum"}).dropna()
        if daily.empty:
            return None
        ema50 = daily["Close"].ewm(span=50, adjust=False).mean()
        import bisect
        midnight = pd.Timestamp(sim_now.date(), tz="UTC")
        pos = daily.index.searchsorted(midnight, side="left") - 1
        if pos < 0:
            return None
        return "BUY" if float(daily["Close"].iloc[pos]) > float(ema50.iloc[pos]) else "SELL"
    except Exception:
        return None


def simulate_pair_chronological(pair: str, cfg: dict) -> list[dict]:
    if cfg["cat"] == "CRYPTO" and cfg["bybit"]:
        df_15m = fetch_hist_bybit(cfg["bybit"], "15", 1000)
        df_1h = fetch_hist_bybit(cfg["bybit"], "60", 600)
    else:
        df_15m = fetch_hist_yf(cfg["yf"], "15m", "30d")
        df_1h = fetch_hist_yf(cfg["yf"], "1h", "60d")

    max_horizon_bars = int((ACTIVE_HORIZON_HOURS * 60) / 15) + 4  # 96 + buffer = 100 bars
    if len(df_15m) < 260 or len(df_1h) < 120:
        return []

    trades = []
    cooldown_until_idx = 0
    total_bars = len(df_15m)

    # Step bar-by-bar chronologically (Zero Look-Ahead Bias)
    for i in range(120, total_bars - max_horizon_bars):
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
            daily_trend=daily_trend_at(slice_1h, sim_now),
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
            tp2 = fill_entry + (3.0 * sl_dist)
        else:
            fill_entry = next_open - total_friction
            sl = fill_entry + sl_dist
            tp1 = fill_entry - (2.0 * sl_dist)
            tp2 = fill_entry - (3.0 * sl_dist)

        created_ts = df_15m.index[i]
        trade_state = {
            "signal_id": f"BT_{pair}_{created_ts.strftime('%Y%m%d%H%M')}",
            "direction": direction,
            "entry": fill_entry,
            "sl": sl,
            "tp1": tp1,
            "tp2": tp2,
            "invalidation_level": sl,
            "created_at": created_ts.isoformat(),
            "entry_filled": 0,
            "filled_at": None,
            "mfe_r": 0.0,
            "mae_r": 0.0,
            "status": "PENDING",
        }

        end_bar = min(i + 1 + max_horizon_bars, total_bars)
        final_eval = None
        exit_idx = i + 1

        for f_idx in range(i + 1, end_bar):
            exit_idx = f_idx
            eval_clock = df_15m.index[f_idx] + pd.Timedelta(minutes=15)
            ev = evaluate_trade_exit(trade_state, df_15m.iloc[:f_idx + 1], eval_clock)
            trade_state["entry_filled"] = 1 if ev.get("entry_filled") else 0
            if ev.get("filled_at"):
                trade_state["filled_at"] = ev["filled_at"]
            trade_state["mfe_r"] = ev.get("mfe_r", trade_state["mfe_r"])
            trade_state["mae_r"] = ev.get("mae_r", trade_state["mae_r"])
            trade_state["status"] = ev.get("status", trade_state["status"])

            if ev["decision"] in ("EXPIRED", "TP1_HIT", "TP2_HIT", "SL_HIT", "EXIT_RECOMMENDED", "TIME_EXIT_RECOMMENDED"):
                final_eval = ev
                break

        if not final_eval:
            continue

        decision = final_eval["decision"]
        if decision == "EXPIRED":
            # Unfilled after 4h -> excluded from win/loss trade stats
            cooldown_until_idx = exit_idx + 1
            continue

        r_val = float(final_eval.get("unrealized_r", 0.0))
        horizon_end_clock = created_ts + pd.Timedelta(hours=ACTIVE_HORIZON_HOURS)
        post_slice = df_15m[df_15m.index <= horizon_end_clock]
        missed_info = evaluate_post_exit_missed_tp(
            {
                **trade_state,
                "closed_at": df_15m.index[exit_idx].isoformat(),
            },
            post_slice,
            horizon_end_clock,
        )

        trades.append({
            "timestamp": created_ts.isoformat(),
            "bar_index": i,
            "pair": pair,
            "strategy": sig["strategy"],
            "decision": decision,
            "outcome_type": final_eval.get("outcome_type", "OPEN"),
            "r": r_val,
            "mfe_r": missed_info["mfe_r"],
            "mae_r": missed_info["mae_r"],
            "missed_tp1": missed_info["missed_tp1"],
            "missed_tp2": missed_info["missed_tp2"],
        })
        cooldown_until_idx = exit_idx + 1

    return trades


def summarize_trades(items: list[dict]) -> dict:
    # Exclude TIMEOUT from forced WIN/LOSS win-rate calculation; report timeouts separately
    actionable = [t for t in items if t.get("outcome_type") != "TIMEOUT"]
    timeouts = sum(1 for t in items if t.get("outcome_type") == "TIMEOUT")
    if not actionable:
        return {
            "trades": 0,
            "timeouts": timeouts,
            "win_rate": 0.0,
            "profit_factor": 0.0,
            "expectancy": 0.0,
            "max_drawdown_r": 0.0,
        }
    wins = sum(1 for t in actionable if t["r"] > 0)
    gw = sum(t["r"] for t in actionable if t["r"] > 0)
    gl = sum(abs(t["r"]) for t in actionable if t["r"] < 0)
    eq = peak = dd = 0.0
    for t in actionable:
        eq += t["r"]
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    n = len(actionable)
    return {
        "trades": n,
        "timeouts": timeouts,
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
            "oos_timeouts": oos_stats["timeouts"],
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
        "exit_engine_version": EXIT_ENGINE_VERSION,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "methodology": f"{ENGINE_VERSION}/{EXIT_ENGINE_VERSION} • Chronological 70/30 Split + 3-Fold Walk-Forward • {UNFILLED_EXPIRY_HOURS}h Unfilled Exp / {ACTIVE_HORIZON_HOURS}h Active Horizon • Next-Bar Open + Spread/Slippage/Comm • Conservative SL-First",
        "walk_forward_folds": wf_windows,
        "by_strategy": by_strategy,
        "by_pair": by_pair_rows,
    }

    with open(BACKTEST_FILE, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    print(f"[{ENGINE_VERSION}/{EXIT_ENGINE_VERSION}] Backtest saved | Total Trades: {len(all_trades)} | OOS Trades: {len(oos_global)}")


if __name__ == "__main__":
    main()
