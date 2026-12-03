def evaluate_post_exit_missed_tp(trade: dict, df_15m: pd.DataFrame, now_utc: pd.Timestamp) -> dict:
    """
    24-hour Post-Exit Missed TP Watch for trades that closed early via EXIT_RECOMMENDED or SL_HIT.
    Tracks whether price subsequently reached TP1 or TP2 within the 24h active horizon.
    """
    direction = str(trade.get("direction") or trade.get("type") or "BUY").upper()
    entry = float(trade.get("entry") or 0.0)
    sl = float(trade.get("sl") or 0.0)
    tp1 = float(trade.get("tp1") or 0.0)
    tp2 = float(trade.get("tp2") or 0.0)

    risk_dist = abs(entry - sl)
    if risk_dist <= 0:
        risk_dist = max(abs(tp1 - entry) / 2.0, 1e-8)

    created_ts = pd.to_datetime(trade.get("created_at"), utc=True, errors="coerce")
    if pd.isna(created_ts):
        created_ts = now_utc - pd.Timedelta(hours=1)

    horizon_end = created_ts + pd.Timedelta(hours=ACTIVE_HORIZON_HOURS)
    closed_ts = pd.to_datetime(trade.get("closed_at") or trade.get("exit_time"), utc=True, errors="coerce")

    mfe_r = float(trade.get("mfe_r") or 0.0)
    mae_r = float(trade.get("mae_r") or 0.0)
    missed_tp1 = int(trade.get("missed_tp1") or 0)
    missed_tp2 = int(trade.get("missed_tp2") or 0)

    if df_15m is not None and not df_15m.empty:
        watch_df = df_15m[df_15m.index <= horizon_end]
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

    still_watching = 1 if now_utc < horizon_end else 0
    return {
        "mfe_r": round(mfe_r, 2),
        "mae_r": round(mae_r, 2),
        "missed_tp1": missed_tp1,
        "missed_tp2": missed_tp2,
        "post_exit_watch": still_watching,
    }
