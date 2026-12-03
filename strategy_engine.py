import pandas as pd

try:
    from strategy_engine import ACTIVE_HORIZON_HOURS
except Exception:
    ACTIVE_HORIZON_HOURS = 24


def evaluate_post_exit_missed_tp(
    trade: dict,
    df_15m: pd.DataFrame,
    now_utc: pd.Timestamp,
    active_horizon_hours: int = ACTIVE_HORIZON_HOURS,
) -> dict:
    """
    24-hour Post-Exit Missed TP Watch for trades that closed early via EXIT_RECOMMENDED or SL_HIT.
    Tracks whether price subsequently reached TP1 or TP2 within the active horizon.
    """
    direction = str(trade.get("direction") or trade.get("type") or "BUY").upper()
    entry = float(trade.get("entry") or 0.0)
    sl = float(trade.get("sl") or 0.0)
    tp1 = float(trade.get("tp1") or 0.0)
    tp2 = float(trade.get("tp2") or 0.0)

    risk_dist = abs(entry - sl)
    if risk_dist <= 0:
        risk_dist = max(abs(tp1 - entry) / 2.0, 1e-8)

    now_ts = pd.to_datetime(now_utc, utc=True, errors="coerce")
    if pd.isna(now_ts):
        now_ts = pd.Timestamp.now(tz="UTC")

    created_ts = pd.to_datetime(trade.get("created_at"), utc=True, errors="coerce")
    if pd.isna(created_ts):
        created_ts = now_ts - pd.Timedelta(hours=1)

    horizon_end = created_ts + pd.Timedelta(hours=float(active_horizon_hours))
    closed_ts = pd.to_datetime(
        trade.get("closed_at") or trade.get("exit_time"),
        utc=True,
        errors="coerce",
    )

    mfe_r = float(trade.get("mfe_r") or 0.0)
    mae_r = float(trade.get("mae_r") or 0.0)
    missed_tp1 = int(trade.get("missed_tp1") or 0)
    missed_tp2 = int(trade.get("missed_tp2") or 0)

    if df_15m is not None and not df_15m.empty:
        df_indexed = df_15m.copy()
        if not isinstance(df_indexed.index, pd.DatetimeIndex):
            if "Datetime" in df_indexed.columns:
                df_indexed["Datetime"] = pd.to_datetime(df_indexed["Datetime"], utc=True, errors="coerce")
                df_indexed = df_indexed.dropna(subset=["Datetime"]).set_index("Datetime")
            elif "timestamp" in df_indexed.columns:
                df_indexed["timestamp"] = pd.to_datetime(df_indexed["timestamp"], utc=True, errors="coerce")
                df_indexed = df_indexed.dropna(subset=["timestamp"]).set_index("timestamp")

        if isinstance(df_indexed.index, pd.DatetimeIndex):
            if df_indexed.index.tz is None:
                df_indexed.index = df_indexed.index.tz_localize("UTC")
            else:
                df_indexed.index = df_indexed.index.tz_convert("UTC")

            watch_df = df_indexed.sort_index()
            watch_df = watch_df[watch_df.index <= horizon_end]
            if not pd.isna(closed_ts):
                watch_df = watch_df[watch_df.index >= closed_ts]

            for _, bar in watch_df.iterrows():
                hi = float(bar["High"])
                lo = float(bar["Low"])
                if direction == "BUY":
                    fav_r = (hi - entry) / risk_dist
                    adv_r = (entry - lo) / risk_dist
                    mfe_r = max(mfe_r, round(fav_r, 2))
                    mae_r = max(mae_r, round(adv_r, 2))
                    if tp1 > 0 and hi >= tp1:
                        missed_tp1 = 1
                    if tp2 > 0 and hi >= tp2:
                        missed_tp2 = 1
                else:
                    fav_r = (entry - lo) / risk_dist
                    adv_r = (hi - entry) / risk_dist
                    mfe_r = max(mfe_r, round(fav_r, 2))
                    mae_r = max(mae_r, round(adv_r, 2))
                    if tp1 > 0 and lo <= tp1:
                        missed_tp1 = 1
                    if tp2 > 0 and lo <= tp2:
                        missed_tp2 = 1

    still_watching = 1 if now_ts < horizon_end else 0
    return {
        "mfe_r": round(mfe_r, 2),
        "mae_r": round(mae_r, 2),
        "missed_tp1": missed_tp1,
        "missed_tp2": missed_tp2,
        "post_exit_watch": still_watching,
    }
