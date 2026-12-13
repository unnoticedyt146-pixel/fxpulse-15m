import os
import json
import time
import subprocess
from datetime import datetime, timedelta, timezone
import requests
import pandas as pd
import yfinance as yf
from PIL import Image, ImageDraw, ImageFont

from strategy_engine import (
    PAIRS,
    ENGINE_VERSION,
    EXIT_ENGINE_VERSION,
    UNFILLED_EXPIRY_HOURS,
    ACTIVE_HORIZON_HOURS,
    evaluate_market_snapshot,
    evaluate_trade_exit,
    evaluate_post_exit_missed_tp,
    get_closed_candles,
    get_decimals,
)
from ai_brain import FXPulseAIBrain

# ==========================================
# CONFIGURATION & RISK EXPOSURE CAPS
# ==========================================
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()

SIGNALS_FILE = "signals.json"
LIVE_URL = "https://fxpulse15m.pages.dev"
SIGNAL_EXPIRY_HOURS = UNFILLED_EXPIRY_HOURS

MAX_OPEN_POSITIONS = 4
MAX_CURRENCY_EXPOSURE = 2
MAX_NEW_SIGNALS_PER_RUN = 2
# Phase 11 playlist daily cap (least-bad variant): max 3 new signals
# per UTC day, stop after 2 SL exits same UTC day.
MAX_NEW_SIGNALS_PER_DAY = 3
MAX_SL_PER_DAY = 2

# Phase 8: high-impact news pause. ForexFactory weekly calendar via the
# public faireconomy mirror. nextweek may 404 — each URL is fail-safe.
NEWS_FEED_URLS = [
    "https://nfs.faireconomy.media/ff_calendar_thisweek.json",
    "https://nfs.faireconomy.media/ff_calendar_nextweek.json",
]
NEWS_WINDOW_MINUTES = 30  # block new entries ±30 min around High events


# ==========================================
# HIGH-IMPACT NEWS CALENDAR (Phase 8)
# ==========================================
def fetch_news_events() -> list:
    """Fetch the economic calendar once per run.

    Returns a list of {"title", "currency", "impact", "time_utc"} dicts
    (time_utc = aware UTC datetime). Fail-safe: any feed error logs a
    warning and contributes no events, so a dead feed never blocks all
    signals.
    """
    events = []
    seen = set()
    for url in NEWS_FEED_URLS:
        try:
            resp = requests.get(url, timeout=10)
            resp.raise_for_status()
            raw = resp.json()
        except Exception as e:
            print(f"News calendar fetch failed ({url}): {e} — continuing without it")
            continue
        for item in raw if isinstance(raw, list) else []:
            try:
                when = datetime.fromisoformat(str(item.get("date", "")))
                if when.tzinfo is None:
                    when = when.replace(tzinfo=timezone.utc)
                when = when.astimezone(timezone.utc)
                title = str(item.get("title", "")).strip()
                currency = str(item.get("country", "")).strip().upper()
                impact = str(item.get("impact", "")).strip()
                key = (title, currency, when.isoformat())
                if not title or not currency or key in seen:
                    continue
                seen.add(key)
                events.append({
                    "title": title,
                    "currency": currency,
                    "impact": impact,
                    "time_utc": when,
                })
            except Exception:
                continue
    events.sort(key=lambda e: e["time_utc"])
    return events


def pair_news_currencies(pair: str, cat: str) -> list:
    """Currencies whose high-impact news pauses this pair."""
    if cat == "FOREX" and "/" in pair:
        return pair.split("/")
    # Metals, indices and crypto are all USD-driven for news purposes.
    return ["USD"]


def news_active_for_pair(pair: str, cat: str, events: list, now_utc,
                         window_minutes: int = NEWS_WINDOW_MINUTES) -> bool:
    """True if a High-impact event for either pair currency is within
    ±window_minutes of now (UTC). Medium/Low impact never blocks."""
    currencies = set(pair_news_currencies(pair, cat))
    now = now_utc.to_pydatetime() if hasattr(now_utc, "to_pydatetime") else now_utc
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    window = timedelta(minutes=window_minutes)
    for e in events:
        if e.get("impact") != "High":
            continue
        if e.get("currency") not in currencies:
            continue
        if abs(e["time_utc"] - now) <= window:
            return True
    return False


def upcoming_news_events(events: list, now_utc, hours: int = 24) -> list:
    """High-impact events in the next `hours`, for signals.json."""
    now = now_utc.to_pydatetime() if hasattr(now_utc, "to_pydatetime") else now_utc
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    horizon = now + timedelta(hours=hours)
    return [
        {
            "title": e["title"],
            "currency": e["currency"],
            "impact": e["impact"],
            "time_utc": e["time_utc"].strftime("%Y-%m-%d %H:%M UTC"),
        }
        for e in events
        if e.get("impact") == "High" and now <= e["time_utc"] <= horizon
    ]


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



def is_exact_duplicate_signal(pair: str, result: dict, signals: list, now_utc) -> bool:
    """Block re-creating an identical signal shortly after it closed.

    Live duplicate (2026-12-11): GBP/USD SELL entry/SL/TP identical at
    05:15 and 05:46 UTC. The first early-exited at 05:30, freeing the
    pair (active_pairs only counts ACTIVE/PENDING), and there was no
    recent-closed/cooldown/fingerprint guard, so the persisting setup
    was created again. Exact levels + 4h window only: a genuinely new
    setup with different levels is never blocked.
    """
    for s in signals:
        if s.get("pair") != pair:
            continue
        if str(s.get("direction") or s.get("type") or "").upper() != str(result.get("type") or "").upper():
            continue
        try:
            if not (float(s.get("entry")) == float(result.get("entry"))
                    and float(s.get("sl")) == float(result.get("sl"))
                    and float(s.get("tp1")) == float(result.get("tp1"))):
                continue
        except (TypeError, ValueError):
            continue
        created = pd.to_datetime(s.get("created_at"), utc=True, errors="coerce")
        if pd.isna(created):
            continue
        age_h = (pd.Timestamp(now_utc) - created).total_seconds() / 3600.0
        if 0 <= age_h <= 4.0:
            return True
    return False


# ==========================================
# MARKET DATA FETCHERS
# ==========================================
def validate_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()
    df = df[["Open", "High", "Low", "Close", "Volume"]].copy()
    df = df.dropna(subset=["Open", "High", "Low", "Close"])
    df = df[~df.index.duplicated(keep="last")].sort_index()
    df = df[(df["Open"] > 0) & (df["High"] >= df["Low"]) & (df["Close"] > 0)]
    return df


_YF_CACHE: dict = {}


def prefetch_yahoo_batch() -> None:
    """Batch-download every PAIRS ticker for the scan intervals in 3
    Yahoo calls instead of ~3 per pair (70 pairs -> rate-limit risk).
    fetch_yfinance_ohlcv serves from this cache, single-fetch fallback."""
    tickers = sorted({c["yf"] for c in PAIRS.values()})
    for interval, period in (("1h", "1mo"), ("15m", "5d"), ("1d", "1y")):
        try:
            df = yf.download(tickers, interval=interval, period=period,
                             progress=False, auto_adjust=True,
                             group_by="ticker", threads=True)
            if df is None or df.empty:
                continue
            for t in tickers:
                try:
                    sub = df[t].dropna(how="all")
                except Exception:
                    continue
                if sub.empty:
                    continue
                if sub.index.tz is None:
                    sub.index = sub.index.tz_localize("UTC")
                else:
                    sub.index = sub.index.tz_convert("UTC")
                _YF_CACHE[(t, interval, period)] = validate_ohlcv(sub.copy())
            print(f"Yahoo batch {interval}/{period}: "
                  f"{sum(1 for k in _YF_CACHE if k[1] == interval)} tickers cached")
        except Exception as e:
            print(f"Yahoo batch error ({interval}): {e}")


def fetch_yfinance_ohlcv(ticker: str, interval: str, period: str) -> pd.DataFrame:
    cached = _YF_CACHE.get((ticker, interval, period))
    if cached is not None:
        return cached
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


def get_daily_trend(ticker: str, now_utc) -> str | None:
    """Phase 2 (V13): daily (1D) trend for one pair.

    Daily candles from Yahoo Finance ("1d", 1y); trend = last COMPLETED
    daily close vs daily EMA50 (BUY if close > EMA50, else SELL).
    Returns None when there is not enough daily history — the engine
    treats None as "no gate" so a feed failure never invents a trend.
    Live note: the backtest derived the same trend by resampling 1h
    bars; daily closes are the same, so the two agree (EMA warm-up
    differs slightly: 1y of daily bars live vs ~60d in backtest).
    """
    try:
        df = fetch_yfinance_ohlcv(ticker, "1d", "1y")
        if df is None or df.empty or len(df) < 5:
            return None
        closes = df["Close"]
        ema50 = closes.ewm(span=50, adjust=False).mean()
        today = pd.Timestamp(now_utc).tz_convert("UTC").normalize()
        done = closes[closes.index < today]
        if done.empty:
            return None
        return "BUY" if float(done.iloc[-1]) > float(ema50.loc[done.index[-1]]) else "SELL"
    except Exception as e:
        print(f"Daily trend unavailable ({ticker}): {e}")
        return None


def fetch_bybit_ohlcv(symbol: str, interval_min: str, limit: int = 220) -> pd.DataFrame:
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


# Buyers vs Sellers — Kraken public trades (crypto only; forex/metals have no
# central buy/sell volume). Fail-safe: never raises, returns empty pairs on error.
KRAKEN_PAIRS = {
    "BTC/USD": "XBTUSD",
    "ETH/USD": "ETHUSD",
    "SOL/USD": "SOLUSD",
    "XRP/USD": "XRPUSD",
    "BNB/USD": "BNBUSD",
}


def fetch_kraken_buy_sell(window_minutes: int = 15) -> dict:
    now_ts = time.time()
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    out = {
        "source": "Kraken",
        "window_minutes": window_minutes,
        "updated_at": now_iso,
        "pairs": {},
    }
    cutoff = now_ts - window_minutes * 60
    for pair, kraken_pair in KRAKEN_PAIRS.items():
        try:
            resp = requests.get(
                "https://api.kraken.com/0/public/Trades",
                params={"pair": kraken_pair},
                timeout=10,
            )
            if resp.status_code != 200:
                print(f"Kraken buy/sell HTTP {resp.status_code} ({pair})")
                continue
            data = resp.json()
            if data.get("error"):
                print(f"Kraken buy/sell error ({pair}): {data['error']}")
                continue
            result = data.get("result") or {}
            trades = []
            for v in result.values():
                if isinstance(v, list):
                    trades = v
                    break
            buy_q = sell_q = 0.0
            n = 0
            t_min = None
            for t in trades:
                try:
                    ts = float(t[2])
                except (TypeError, ValueError, IndexError):
                    continue
                if ts < cutoff:
                    continue
                try:
                    quote = float(t[0]) * float(t[1])
                except (TypeError, ValueError, IndexError):
                    continue
                if t[3] == "b":
                    buy_q += quote
                elif t[3] == "s":
                    sell_q += quote
                else:
                    continue
                n += 1
                t_min = ts if t_min is None else min(t_min, ts)
            total = buy_q + sell_q
            out["pairs"][pair] = {
                "buy_usd": round(buy_q, 2),
                "sell_usd": round(sell_q, 2),
                "buy_pct": round(100.0 * buy_q / total, 1) if total > 0 else None,
                "trades": n,
                "window_minutes_covered": round((now_ts - t_min) / 60.0, 1) if t_min else 0.0,
            }
        except Exception as e:
            print(f"Kraken buy/sell error ({pair}): {e}")
    return out


def get_market_feeds(cfg: dict) -> tuple[pd.DataFrame, pd.DataFrame, str, dict]:
    if cfg["cat"] == "CRYPTO" and cfg["bybit"]:
        df_1h = fetch_bybit_ohlcv(cfg["bybit"], "60", 240)
        df_15m = fetch_bybit_ohlcv(cfg["bybit"], "15", 240)
        deriv = fetch_crypto_derivatives(cfg["bybit"])
        if len(df_15m) >= 85 and len(df_1h) >= 85:
            return df_1h, df_15m, f"Bybit Linear ({cfg['bybit']})", {"crypto_metrics": deriv}

    df_1h = fetch_yfinance_ohlcv(cfg["yf"], "1h", "1mo")
    df_15m = fetch_yfinance_ohlcv(cfg["yf"], "15m", "5d")
    return df_1h, df_15m, f"Yahoo Finance Feed ({cfg['yf']})", {}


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
# SKEPTICAL GROQ AI AUDITOR (READ-ONLY GATEKEEPER)
# ==========================================
def verify_with_skeptical_groq(setup: dict) -> tuple[bool, str]:
    """
    Condition 3: AI Authority is strictly Read-Only Approval/Rejection.
    AI receives last 15 closed candles OHLC, ATR, Entry Extension, and levels.
    AI CANNOT modify Entry, SL, TP, or Risk. Temperature = 0.05, REJECT-first.
    """
    # NOTE (2026-12-10): the auditor is an ADD-ON live gate — V16 was backtested
    # WITHOUT it. A dead auditor (bad key / dead model / API down) must not block
    # every signal forever, so API failures fail OPEN with a loud warning and a
    # visible ai_verdict note. Only an AI rejection on the merits (a successful
    # API call returning approved=false) still blocks a signal. The Groq key
    # still needs fixing for the AI check to work again.
    if not GROQ_API_KEY:
        print("WARNING: Groq auditor unavailable (no API key) - fail-open: signal allowed, auditor bypassed")
        return True, "Groq auditor unavailable (no API key) - auditor bypassed (fail-open)"

    audit_packet = {
        "pair": setup["pair"],
        "direction": setup["type"],
        "regime": setup["regime"],
        "strategy": setup["strategy"],
        "quantitative_score": setup["score"],
        "signal_candle_time": setup["signal_candle_time"],
        "entry_price": setup["entry"],
        "stop_loss": setup["sl"],
        "take_profit_1": setup["tp1"],
        "risk_reward": setup["rr_ratio"],
        "closed_candle_atr": setup["atr_closed"],
        "entry_extension_atr": setup["entry_extension_atr"],
        "confirmations": setup["confirmations"],
        "conflicts": setup["conflicts"],
        "last_15_closed_candles_ohlc": setup.get("recent_15_candles", []),
    }

    prompt = (
        "You are a SKEPTICAL Senior Risk Auditor. Your default stance is REJECT unless the price action "
        "in the last 15 closed 15M candles clearly validates the setup.\n"
        "Inspect the OHLC sequence, Entry Extension ATR, Stop Loss placement, and room to TP1.\n"
        "REJECT immediately if:\n"
        "1. Price is chasing an exhausted move or slamming directly into an obvious opposing swing high/low.\n"
        "2. Consecutive opposing rejection wicks invalidate the proposed direction.\n"
        "3. Stop Loss sits inside normal 15M noise.\n"
        "You have ZERO authority to alter Entry, SL, TP, or Risk—only approve or reject.\n"
        'Respond ONLY in valid JSON: {"approved": true/false, "note": "concise 1-sentence audit verdict"}.\n\n'
        f"{json.dumps(audit_packet, indent=2)}"
    )

    try:
        resp = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {GROQ_API_KEY}",
                "Content-Type": "application/json",
            },
            json={
                # NOTE (2026-12-10): llama-3.3-70b-versatile was shut down by Groq on
                # 2026-08-16; every call to it returns 400/404. Using Groq's
                # recommended replacement openai/gpt-oss-120b.
                "model": "openai/gpt-oss-120b",
                "messages": [
                    {"role": "system", "content": "Output valid JSON only. Default to skeptical rejection on flawed structure."},
                    {"role": "user", "content": prompt},
                ],
                "temperature": 0.05,
                "max_tokens": 140,
                "response_format": {"type": "json_object"},
            },
            timeout=25,
        )
        if resp.status_code != 200:
            print(f"WARNING: Groq auditor API error: HTTP {resp.status_code} - {resp.text[:200]} - fail-open: signal allowed, auditor bypassed")
            return True, "Groq auditor API error - auditor bypassed (fail-open)"

        parsed = json.loads(resp.json()["choices"][0]["message"]["content"])
        approved = bool(parsed.get("approved", False))
        note = str(parsed.get("note", "Audited against last 15 closed candles."))
        return approved, note
    except Exception as e:
        print(f"WARNING: Groq auditor fallback: {e} - fail-open: signal allowed, auditor bypassed")
        return True, "Groq auditor exception - auditor bypassed (fail-open)"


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

            draw.text((W // 2, 105), f"{sig['regime'].upper()} • {ENGINE_VERSION}", fill=(148, 163, 184), font=font_md, anchor="mm")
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
                ("ENTRY (SPREAD-ADJUSTED)", f"{sig['entry']}", (56, 189, 248)),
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
            draw.text((140, 1525), f"Confluence Score: {score}/100 • Ext: {sig.get('entry_extension_atr', 0)}x ATR", fill=(226, 232, 240), font=font_sm, anchor="lm")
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
# TELEGRAM DELIVERY & OUTBOX DISPATCHER
# ==========================================
def send_telegram_signal(sig: dict):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return

    is_buy = sig["type"] == "BUY"
    emoji = "🟢" if is_buy else "🔴"
    pair_tag = "#" + sig["pair"].replace("/", "")

    caption_text = (
        f"{emoji} <b>{sig['type']} — {sig['pair']} (15M • {ENGINE_VERSION})</b>\n"
        f"🧭 <b>Regime:</b> {sig['regime']} | <b>{sig['strategy']}</b>\n"
        f"🕯️ <b>Closed Signal Candle:</b> <code>{sig['signal_candle_time']}</code>\n\n"
        f"🎯 <b>Entry (Spread-Adj):</b> <code>{sig['entry']}</code> (Ext: {sig['entry_extension_atr']}x ATR)\n"
        f"🛑 <b>Stop Loss:</b> <code>{sig['sl']}</code> (-{sig['pips_sl']})\n"
        f"✅ <b>Take Profit 1 (1:2 R:R):</b> <code>{sig['tp1']}</code> (+{sig['pips_tp1']})\n"
        f"🚀 <b>Take Profit 2:</b> <code>{sig['tp2']}</code>\n\n"
        f"📊 <b>Score:</b> {sig['score']}/100 | <b>AI Audit:</b> {sig.get('ai_verdict', 'Approved')}\n"
        f"✔️ <b>Confirmations:</b> {', '.join(sig['confirmations'][:3])}\n"
        f"❌ <b>Invalidation:</b> {sig['invalidation_reason']}\n"
        f"⏳ <b>Unfilled Expiry:</b> {sig['expires_at']} | <b>Source:</b> {sig['data_source']}\n\n"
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


def send_telegram_update(msg: str) -> tuple[bool, str]:
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return False, "Telegram credentials not configured"
    try:
        resp = requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
            json={"chat_id": TELEGRAM_CHAT_ID, "text": msg, "parse_mode": "HTML"},
            timeout=15,
        )
        if resp.status_code == 200 and resp.json().get("ok"):
            return True, ""
        return False, f"HTTP {resp.status_code}: {resp.text[:120]}"
    except Exception as e:
        return False, str(e)


def dispatch_telegram_outbox(brain: FXPulseAIBrain):
    """At-Least-Once Outbox Dispatcher with SENDING/SENT/FAILED state transitions and retry cap."""
    pending_items = brain.claim_pending_outbox_messages()
    for item in pending_items:
        ok, err = send_telegram_update(item["payload_text"])
        brain.mark_outbox_result(item["event_id"], ok, err)


# ==========================================
# V1.1 LIFECYCLE, SMART EXIT & MISSED TP TRACKER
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


def _build_mistake_report(sig: dict, outcome_type: str, r_val: float, exit_eval: dict) -> dict:
    tags = []
    if outcome_type == "LOSS":
        tags.append("STOP_LOSS_HIT")
    elif outcome_type == "EARLY_EXIT":
        tags.append("STRUCTURAL_EXIT")
        if float(exit_eval.get("mfe_r", 0.0)) >= 1.2:
            tags.append("PREMATURE_EXIT_AFTER_MFE")
    elif outcome_type == "TIMEOUT":
        tags.append("HORIZON_TIMEOUT_24H")

    reasons_str = ", ".join(exit_eval.get("reasons", []))
    return {
        "outcome_category": outcome_type,
        "tags": tags,
        "summary": f"{sig.get('pair')} {sig.get('type')} [{outcome_type}] R={r_val} | {reasons_str}",
    }


def update_signal_lifecycles(signals: list, now_utc: pd.Timestamp, brain: FXPulseAIBrain) -> list:
    now_str = now_utc.strftime("%Y-%m-%d %H:%M UTC")

    for sig in signals:
        pair = sig.get("pair")
        cfg = PAIRS.get(pair)
        if not cfg:
            continue

        sig_id = sig.get("id") or f"{pair.replace('/', '')}_{sig.get('created_at', now_str)}"
        sig["id"] = sig_id
        direction_val = str(sig.get("direction") or sig.get("type") or "BUY").upper()
        sig["direction"] = direction_val

        brain.record_new_signal({
            "id": sig_id,
            "symbol": pair,
            "pair": pair,
            "category": cfg["cat"],
            "direction": direction_val,
            "type": direction_val,
            "strategy": sig.get("strategy", "Strategy A"),
            "regime": sig.get("regime", "Trending"),
            "session": sig.get("session", "Unknown"),
            "score": sig.get("score", 70),
            "entry": sig["entry"],
            "sl": sig["sl"],
            "tp1": sig["tp1"],
            "tp2": sig["tp2"],
            "invalidation_level": sig.get("invalidation_price", sig["sl"]),
            "timestamp": sig.get("created_at", now_str),
        })

        current_status = sig.get("status", "ACTIVE")
        is_open_or_pending = current_status in ("ACTIVE", "PENDING", "WARNING")
        post_exit_watch = bool(sig.get("post_exit_watch", 0))

        if not is_open_or_pending and not post_exit_watch:
            continue

        df_raw = fetch_bybit_ohlcv(cfg["bybit"], "15", 120) if (cfg["cat"] == "CRYPTO" and cfg["bybit"]) else fetch_yfinance_ohlcv(cfg["yf"], "15m", "3d")
        df_15m = get_closed_candles(df_raw, now_utc, 15)
        # Empty df (weekend-frozen forex / feed gap): still evaluate below so
        # expiry/time-exit deadlines fire on the clock instead of stranding
        # the card ACTIVE indefinitely.

        decimals = get_decimals(float(sig["entry"]))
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

        if not is_open_or_pending and post_exit_watch:
            trade_watch_ctx = {
                **sig,
                "direction": direction_val,
            }
            watch_res = evaluate_post_exit_missed_tp(trade_watch_ctx, df_15m, now_utc)
            sig["mfe_r"] = watch_res["mfe_r"]
            sig["mae_r"] = watch_res["mae_r"]
            sig["missed_tp1"] = watch_res["missed_tp1"]
            sig["missed_tp2"] = watch_res["missed_tp2"]
            sig["post_exit_watch"] = watch_res["post_exit_watch"]
            brain.update_trade_lifecycle(sig_id, {
                "mfe_r": watch_res["mfe_r"],
                "mae_r": watch_res["mae_r"],
                "missed_tp1": watch_res["missed_tp1"],
                "missed_tp2": watch_res["missed_tp2"],
                "post_exit_watch": watch_res["post_exit_watch"],
            })
            continue

        trade_ctx = {
            "signal_id": sig_id,
            "direction": direction_val,
            "entry": sig["entry"],
            "sl": sig["sl"],
            "tp1": sig["tp1"],
            "tp2": sig["tp2"],
            "invalidation_level": sig.get("invalidation_price", sig["sl"]),
            "created_at": sig.get("created_at", now_str),
            "entry_filled": 1 if sig.get("entry_filled") or current_status != "PENDING" else 0,
            "filled_at": sig.get("filled_at"),
            "mfe_r": sig.get("mfe_r", 0.0),
            "mae_r": sig.get("mae_r", 0.0),
            "status": current_status,
            "candles": sig.get("candles"),
            "ref_close": sig.get("ref_close"),
        }

        ev = evaluate_trade_exit(trade_ctx, df_15m, now_utc)
        sig["entry_filled"] = 1 if ev.get("entry_filled") else 0
        if ev.get("filled_at") and not sig.get("filled_at"):
            sig["filled_at"] = ev["filled_at"]
        sig["mfe_r"] = ev.get("mfe_r", 0.0)
        sig["mae_r"] = ev.get("mae_r", 0.0)
        sig["exit_decision"] = ev["decision"]
        sig["exit_reasons"] = ev.get("reasons", [])

        decision = ev["decision"]
        outcome_type = ev.get("outcome_type", "OPEN")

        if decision == "EXPIRED":
            sig["status"] = "EXPIRED"
            sig["exit_time"] = now_str
            sig["r_multiple"] = 0.0
            sig["post_exit_watch"] = 0
            brain.update_trade_lifecycle(
                sig_id,
                {"status": "EXPIRED", "closed_at": now_str, "realized_r": 0.0, "exit_decision": "EXPIRED", "post_exit_watch": 0},
                report={"outcome_category": "EXPIRED", "tags": ["UNFILLED_4H"], "summary": f"{pair} unfilled after {UNFILLED_EXPIRY_HOURS}h"},
            )

        elif decision == "EXIT_RECOMMENDED":
            r_val = float(ev.get("unrealized_r", 0.0))
            sig["status"] = "EXIT_RECOMMENDED"
            sig["exit_time"] = now_str
            sig["r_multiple"] = r_val
            sig["post_exit_watch"] = 1
            reasons_txt = "; ".join(ev.get("reasons", []))
            alert_msg = (
                f"⚠️ <b>EXIT RECOMMENDED ({EXIT_ENGINE_VERSION}) — {pair} {direction_val}</b>\n"
                f"📉 <b>Unrealized R:</b> <code>{r_val:+.2f}R</code> | <b>MFE:</b> {sig['mfe_r']:+.2f}R\n"
                f"🔍 <b>Reasons:</b> {reasons_txt}\n"
                f"👁️ 24h Post-Exit Missed TP watch active."
            )
            brain.record_exit_event_with_outbox(sig_id, "FIRST_EXIT_ALERT", ev, alert_msg)
            brain.update_trade_lifecycle(
                sig_id,
                {
                    "status": "EXIT_RECOMMENDED",
                    "closed_at": now_str,
                    "realized_r": r_val,
                    "mfe_r": sig["mfe_r"],
                    "mae_r": sig["mae_r"],
                    "exit_decision": "EXIT_RECOMMENDED",
                    "post_exit_watch": 1,
                },
                report=_build_mistake_report(sig, "EARLY_EXIT", r_val, ev),
            )

        elif decision == "TIME_EXIT_RECOMMENDED":
            r_val = float(ev.get("unrealized_r", 0.0))
            sig["status"] = "TIME_EXIT_RECOMMENDED"
            sig["outcome_type"] = "TIMEOUT"
            sig["exit_time"] = now_str
            sig["r_multiple"] = r_val
            sig["post_exit_watch"] = 0
            reasons_txt = "; ".join(ev.get("reasons", []))
            alert_msg = (
                f"⏱️ <b>TIME EXIT RECOMMENDED ({ACTIVE_HORIZON_HOURS}h) — {pair} {direction_val}</b>\n"
                f"📌 <b>Outcome:</b> TIMEOUT | <b>Unrealized R:</b> <code>{r_val:+.2f}R</code>\n"
                f"ℹ️ {reasons_txt}"
            )
            brain.record_exit_event_with_outbox(sig_id, "TIME_EXIT_24H", ev, alert_msg)
            brain.update_trade_lifecycle(
                sig_id,
                {
                    "status": "TIME_EXIT_RECOMMENDED",
                    "closed_at": now_str,
                    "realized_r": r_val,
                    "mfe_r": sig["mfe_r"],
                    "mae_r": sig["mae_r"],
                    "exit_decision": "TIME_EXIT_RECOMMENDED",
                    "post_exit_watch": 0,
                },
                report=_build_mistake_report(sig, "TIMEOUT", r_val, ev),
            )

        elif decision in ("TP1_HIT", "TP2_HIT", "SL_HIT"):
            r_val = float(ev.get("unrealized_r", 0.0))
            sig["status"] = decision
            sig["exit_time"] = now_str
            sig["r_multiple"] = r_val
            sig["post_exit_watch"] = 1 if decision == "SL_HIT" else 0
            brain.record_exit_event_with_outbox(sig_id, decision, ev, None)
            brain.update_trade_lifecycle(
                sig_id,
                {
                    "status": decision,
                    "closed_at": now_str,
                    "realized_r": r_val,
                    "mfe_r": sig["mfe_r"],
                    "mae_r": sig["mae_r"],
                    "exit_decision": decision,
                    "post_exit_watch": sig["post_exit_watch"],
                },
                report=_build_mistake_report(sig, outcome_type, r_val, ev),
            )

        elif decision == "WARNING":
            sig["status"] = "ACTIVE"
            brain.record_exit_event_with_outbox(sig_id, "WARNING_WEAKNESS", ev, None)
            brain.update_trade_lifecycle(
                sig_id,
                {"mfe_r": sig["mfe_r"], "mae_r": sig["mae_r"], "exit_decision": "WARNING"},
            )

        else:
            sig["status"] = "ACTIVE" if sig.get("entry_filled") else "PENDING"
            brain.update_trade_lifecycle(
                sig_id,
                {"mfe_r": sig["mfe_r"], "mae_r": sig["mae_r"], "exit_decision": "HOLD"},
            )

    return signals


def compute_performance_stats(signals: list) -> dict:
    closed = [s for s in signals if s.get("status") in ("TP1 HIT", "TP2 HIT", "SL HIT", "STOP LOSS HIT", "TP1_HIT", "TP2_HIT", "SL_HIT", "EXIT_RECOMMENDED")]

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

    # Hygiene: orphan rows (no strategy, no r_multiple, no candle time)
    # are incomplete records, not -1.0R losses. Exclude them from the
    # closed-trade stats and count them separately (see orphan_count).
    orphans = [s for s in closed
               if not s.get("strategy") and s.get("r_multiple") is None
               and not s.get("signal_candle_time")]
    closed = [s for s in closed if s not in orphans]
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
    overall["expired_count"] = sum(1 for s in signals if s.get("status") == "EXPIRED")
    overall["timeout_count"] = sum(1 for s in signals if s.get("status") == "TIME_EXIT_RECOMMENDED")
    overall["orphan_count"] = len(orphans)
    return overall


# ==========================================
# MAIN SCANNER ORCHESTRATOR
# ==========================================
def main():
    now_utc = pd.Timestamp.now(tz="UTC")
    now_utc_str = now_utc.strftime("%Y-%m-%d %H:%M UTC")
    brain = FXPulseAIBrain()

    db = load_database()
    signals = update_signal_lifecycles(db["signals"], now_utc, brain)
    dispatch_telegram_outbox(brain)

    btc_1h_raw = fetch_bybit_ohlcv("BTCUSDT", "60", 60)
    if btc_1h_raw.empty:
        btc_1h_raw = fetch_yfinance_ohlcv("BTC-USD", "1h", "7d")
    btc_1h = get_closed_candles(btc_1h_raw, now_utc, 60)
    btc_bias = "BUY" if (len(btc_1h) >= 12 and float(btc_1h["Close"].iloc[-1]) > float(btc_1h["Close"].iloc[-12])) else "SELL"

    prefetch_yahoo_batch()

    fx_returns = {}
    for p, c in PAIRS.items():
        if c["cat"] == "FOREX":
            df_tmp = get_closed_candles(fetch_yfinance_ohlcv(c["yf"], "1h", "3d"), now_utc, 60)
            if len(df_tmp) >= 6:
                fx_returns[p] = (float(df_tmp["Close"].iloc[-1]) - float(df_tmp["Close"].iloc[-6])) / float(df_tmp["Close"].iloc[-6]) * 100
    currency_strength = compute_currency_strength(fx_returns)

    active_signals = [s for s in signals if s.get("status") in ("ACTIVE", "PENDING")]
    active_pairs = {s.get("pair") for s in active_signals}
    market_scan = []
    new_signals = 0

    # Phase 8: fetch the news calendar once per run (fail-safe inside).
    news_events = fetch_news_events()
    print(f"News calendar: {len(news_events)} events loaded, "
          f"{len(upcoming_news_events(news_events, now_utc))} high-impact in next 24h")

    _today = now_utc.strftime("%Y-%m-%d")
    signals_today = sum(1 for s in signals
                        if str(s.get("created_at", "")).startswith(_today))
    sl_today = sum(1 for s in signals
                   if s.get("status") == "SL_HIT"
                   and str(s.get("exit_time", "")).startswith(_today))
    print(f"Playlist daily cap: {signals_today}/{MAX_NEW_SIGNALS_PER_DAY} "
          f"signals today, {sl_today}/{MAX_SL_PER_DAY} SL today")

    for pair, cfg in PAIRS.items():
        if pair in active_pairs:
            market_scan.append({
                "pair": pair,
                "category": cfg["cat"],
                "decision": "ACTIVE",
                "regime": "Active Trade",
                "strategy": "Managing Open Position",
                "score": 85,
                "wait_reason": "Position currently active/monitoring on dashboard",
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

        df_1h, df_15m, data_source, extra_ctx = get_market_feeds(cfg)
        result = evaluate_market_snapshot(
            pair=pair,
            cfg=cfg,
            df_1h_raw=df_1h,
            df_15m_raw=df_15m,
            now_utc=now_utc,
            btc_bias=btc_bias,
            currency_strength=currency_strength,
            data_source=data_source,
            # Phase 2 (V16, adapted for V1.2 bot.py): wire the live 1D
            # trend into the engine. Other engine args keep V1.2 defaults
            # (spread 1.0x etc.) exactly as backtested; the shipped patch
            # was written against V1.3 bot.py, so its spread/news/exposure
            # lines do not apply here.
            daily_trend=get_daily_trend(cfg["yf"], now_utc),
            # Phase 8: pause new entries ±30 min around high-impact
            # news for either currency of the pair (engine NEWS_RISK gate).
            high_impact_news_active=news_active_for_pair(pair, cfg["cat"], news_events, now_utc),
        )

        if result["decision"] in ("BUY", "SELL"):
            if signals_today >= MAX_NEW_SIGNALS_PER_DAY or sl_today >= MAX_SL_PER_DAY:
                market_scan.append({
                    "pair": pair,
                    "category": cfg["cat"],
                    "decision": "WAIT",
                    "regime": result["regime"],
                    "strategy": result["strategy"],
                    "score": result["score"],
                    "wait_reason": "Playlist daily cap reached (max 3/day, stop after 2 SL) — no new signals today",
                })
                continue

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

            if is_exact_duplicate_signal(pair, result, signals, now_utc):
                market_scan.append({
                    "pair": pair,
                    "category": cfg["cat"],
                    "decision": "WAIT",
                    "regime": result["regime"],
                    "strategy": result["strategy"],
                    "score": result["score"],
                    "wait_reason": "Exact duplicate of a signal created in the last 4h — blocked",
                })
                continue

            approved, ai_note = verify_with_skeptical_groq(result)
            if not approved:
                market_scan.append({
                    "pair": pair,
                    "category": cfg["cat"],
                    "decision": "WAIT",
                    "regime": result["regime"],
                    "strategy": result["strategy"],
                    "score": result["score"],
                    "wait_reason": f"Skeptical AI Rejected: {ai_note}",
                })
                continue

            sig_id = f"{pair.replace('/', '')}_{now_utc.strftime('%Y%m%d%H%M')}"
            result["id"] = sig_id
            result["symbol"] = pair
            result["direction"] = result["type"]
            result["created_at"] = now_utc_str
            result["expires_at"] = (now_utc + timedelta(hours=SIGNAL_EXPIRY_HOURS)).strftime("%Y-%m-%d %H:%M UTC")
            result["status"] = "ACTIVE"
            result["entry_filled"] = 1
            result["mfe_r"] = 0.0
            result["mae_r"] = 0.0
            result["missed_tp1"] = 0
            result["missed_tp2"] = 0
            result["post_exit_watch"] = 0
            result["ai_verdict"] = ai_note
            result.update(extra_ctx)

            brain.record_new_signal(result)

            clean_sig = {k: v for k, v in result.items() if k not in ("sparkline", "recent_15_candles")}
            signals.insert(0, clean_sig)
            active_signals.append(clean_sig)
            send_telegram_signal(result)
            new_signals += 1
            signals_today += 1

            market_scan.append({
                "pair": pair,
                "category": cfg["cat"],
                "decision": result["decision"],
                "regime": result["regime"],
                "strategy": result["strategy"],
                "score": result["score"],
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

    brain.export_dashboard_state()

    try:
        buy_sell = fetch_kraken_buy_sell(15)
    except Exception as e:
        print(f"Kraken buy/sell failed: {e}")
        buy_sell = {"source": "Kraken", "window_minutes": 15, "updated_at": now_utc_str, "pairs": {}}

    trimmed_signals = []
    for idx, s in enumerate(signals[:500]):
        if idx >= 40 and "candles" in s:
            s = {k: v for k, v in s.items() if k != "candles"}
        trimmed_signals.append(s)

    out_db = {
        "engine_version": ENGINE_VERSION,
        "exit_engine_version": EXIT_ENGINE_VERSION,
        "updated_at": now_utc_str,
        "btc_bias": btc_bias,
        "currency_strength": currency_strength,
        "buy_sell": buy_sell,
        "news_events": upcoming_news_events(news_events, now_utc),
        "performance": compute_performance_stats(trimmed_signals),
        "market_scan": market_scan,
        "signals": trimmed_signals,
    }

    with open(SIGNALS_FILE, "w", encoding="utf-8") as f:
        json.dump(out_db, f, indent=2)

    print(f"[{ENGINE_VERSION}/{EXIT_ENGINE_VERSION}] Scan complete ({now_utc_str}) | New Signals: {new_signals} | Active: {len(active_signals)}")


if __name__ == "__main__":
    main()
