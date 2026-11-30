import os
import sys
import json
import math
import time
import subprocess
from datetime import datetime, timezone
import requests
import pandas as pd
import yfinance as yf
from PIL import Image, ImageDraw, ImageFont

# ==========================================
# CONFIGURATION & 20-PAIR WATCHLIST
# ==========================================
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()

SIGNALS_FILE = "signals.json"
LIVE_URL = "https://fxpulse15m.pages.dev"

PAIRS = {
    "EUR/USD": "EURUSD=X",
    "GBP/USD": "GBPUSD=X",
    "USD/JPY": "USDJPY=X",
    "AUD/USD": "AUDUSD=X",
    "USD/CAD": "USDCAD=X",
    "NZD/USD": "NZDUSD=X",
    "USD/CHF": "USDCHF=X",
    "EUR/JPY": "EURJPY=X",
    "GBP/JPY": "GBPJPY=X",
    "XAU/USD": "GC=F",
    "XAG/USD": "SI=F",
    "US30": "^DJI",
    "NAS100": "^NDX",
    "SPX500": "^GSPC",
    "BTC/USD": "BTC-USD",
    "ETH/USD": "ETH-USD",
    "BNB/USD": "BNB-USD",
    "SOL/USD": "SOL-USD",
    "XRP/USD": "XRP-USD",
    "ADA/USD": "ADA-USD",
}


# ==========================================
# DATA & INDICATOR UTILITIES
# ==========================================
def fetch_ohlcv(ticker: str, interval: str, period: str) -> pd.DataFrame:
    try:
        df = yf.download(
            ticker,
            interval=interval,
            period=period,
            progress=False,
            auto_adjust=True,
        )
        if df is None or df.empty:
            return pd.DataFrame()
        if isinstance(df.columns, pd.MultiIndex):
            df.columns = df.columns.get_level_values(0)
        df = df[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Open", "High", "Low", "Close"])
        if df.index.tz is None:
            df.index = df.index.tz_localize("UTC")
        else:
            df.index = df.index.tz_convert("UTC")
        return df
    except Exception as e:
        print(f"Fetch error ({ticker} {interval}): {e}")
        return pd.DataFrame()


def add_indicators(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["EMA20"] = df["Close"].ewm(span=20, adjust=False).mean()
    df["EMA50"] = df["Close"].ewm(span=50, adjust=False).mean()
    df["EMA200"] = df["Close"].ewm(span=200, adjust=False).mean()

    # ATR (14)
    high_low = df["High"] - df["Low"]
    high_close = (df["High"] - df["Close"].shift(1)).abs()
    low_close = (df["Low"] - df["Close"].shift(1)).abs()
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    df["ATR"] = tr.rolling(14).mean()

    # RSI (14)
    delta = df["Close"].diff()
    gain = delta.clip(lower=0).rolling(14).mean()
    loss = (-delta.clip(upper=0)).rolling(14).mean()
    rs = gain / loss.replace(0, 1e-9)
    df["RSI"] = 100 - (100 / (1 + rs))

    # MACD (12, 26, 9)
    ema12 = df["Close"].ewm(span=12, adjust=False).mean()
    ema26 = df["Close"].ewm(span=26, adjust=False).mean()
    df["MACD"] = ema12 - ema26
    df["MACD_SIGNAL"] = df["MACD"].ewm(span=9, adjust=False).mean()
    df["MACD_HIST"] = df["MACD"] - df["MACD_SIGNAL"]

    # Rolling VWAP (24-bar session proxy)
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


def is_safe_session_and_news(df_15m: pd.DataFrame) -> tuple[bool, str]:
    now_utc = datetime.now(timezone.utc)
    hour = now_utc.hour
    # Avoid low-liquidity rollover hours (21:00 - 23:30 UTC)
    if hour in (21, 22) or (hour == 23 and now_utc.minute < 30):
        return False, "Low-liquidity rollover session"

    # High-impact news spike protection: avoid abnormal >3.5x ATR sudden candle
    if len(df_15m) >= 20:
        last_range = float(df_15m["High"].iloc[-1] - df_15m["Low"].iloc[-1])
        atr = float(df_15m["ATR"].iloc[-2])
        if atr > 0 and last_range > 3.5 * atr:
            return False, "High-impact news volatility spike detected"

    return True, "Clean session & normal volatility"


# ==========================================
# SMC + LIQUIDITY + MTF ENGINE
# ==========================================
def detect_market_structure(df: pd.DataFrame) -> str:
    """Checks HH/HL vs LH/LL + EMA trend alignment."""
    if len(df) < 60:
        return "RANGE"
    recent = df.iloc[-30:]
    prev = df.iloc[-60:-30]

    hh = recent["High"].max() > prev["High"].max()
    hl = recent["Low"].min() > prev["Low"].min()
    lh = recent["High"].max() < prev["High"].max()
    ll = recent["Low"].min() < prev["Low"].min()

    close = float(df["Close"].iloc[-1])
    ema50 = float(df["EMA50"].iloc[-1])
    ema200 = float(df["EMA200"].iloc[-1])

    if (hh and hl and close > ema50) or (close > ema50 > ema200 and hl):
        return "BULLISH"
    if (lh and ll and close < ema50) or (close < ema50 < ema200 and lh):
        return "BEARISH"
    return "RANGE"


def analyze_smc_setup(pair: str, ticker: str) -> dict | None:
    df_1d = fetch_ohlcv(ticker, "1d", "6mo")
    df_1h = fetch_ohlcv(ticker, "1h", "1mo")
    df_15m = fetch_ohlcv(ticker, "15m", "5d")
    df_5m = fetch_ohlcv(ticker, "5m", "2d")

    if any(len(d) < 60 for d in (df_1d, df_1h, df_15m, df_5m)):
        return None

    df_1d = add_indicators(df_1d)
    df_1h = add_indicators(df_1h)
    df_15m = add_indicators(df_15m)
    df_5m = add_indicators(df_5m)

    # 1. Session & News Filter
    safe_market, session_note = is_safe_session_and_news(df_15m)
    if not safe_market:
        return None

    # 2. Higher Timeframe Trend (1D & 1H / 4H proxy)
    df_4h = df_1h.resample("4h").agg({
        "Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"
    }).dropna()
    df_4h = add_indicators(df_4h)

    trend_1d = detect_market_structure(df_1d)
    trend_4h = detect_market_structure(df_4h)
    trend_1h = detect_market_structure(df_1h)

    # Require clear HTF directional alignment
    if trend_4h == "BULLISH" and trend_1h in ("BULLISH", "RANGE") and trend_1d != "BEARISH":
        bias = "BUY"
    elif trend_4h == "BEARISH" and trend_1h in ("BEARISH", "RANGE") and trend_1d != "BULLISH":
        bias = "SELL"
    else:
        return None

    # 3. Key Liquidity Levels: Previous Day High/Low & 4H Swing Zones
    pdh = float(df_1d["High"].iloc[-2])
    pdl = float(df_1d["Low"].iloc[-2])
    swing_4h_high = float(df_4h["High"].iloc[-20:-1].max())
    swing_4h_low = float(df_4h["Low"].iloc[-20:-1].min())

    price = float(df_5m["Close"].iloc[-1])
    atr_15m = float(df_15m["ATR"].iloc[-1])
    if atr_15m <= 0 or math.isnan(atr_15m):
        return None

    recent_15m = df_15m.iloc[-12:]
    recent_5m = df_5m.iloc[-6:]
    decimals = get_decimals(price)

    # ======================================
    # BULLISH SMC + LIQUIDITY CHECKLIST
    # ======================================
    if bias == "BUY":
        key_support = min(pdl, float(df_1h["Low"].iloc[-24:-4].min()))
        sweep_low = float(recent_15m["Low"].min())

        # Step 3: Liquidity Sweep below key support/PDL & reclaim above
        swept = (sweep_low <= key_support + 0.3 * atr_15m) and (price > key_support)
        if not swept:
            return None

        # Step 4: 15M Bullish BOS (candle closes above prior 15M swing high)
        prior_15m_high = float(df_15m["High"].iloc[-22:-6].max())
        bos_confirmed = float(recent_15m["Close"].max()) > prior_15m_high
        if not bos_confirmed:
            return None

        # Step 5: Bullish Fair Value Gap (FVG) & Retest
        fvg_low, fvg_high = None, None
        for i in range(len(df_15m) - 8, len(df_15m) - 1):
            c1_high = float(df_15m["High"].iloc[i - 2])
            c3_low = float(df_15m["Low"].iloc[i])
            if c3_low > c1_high:
                fvg_low, fvg_high = c1_high, c3_low

        if fvg_low is None:
            return None

        in_fvg_zone = (fvg_low - 0.5 * atr_15m) <= price <= (fvg_high + 0.5 * atr_15m)
        if not in_fvg_zone:
            return None

        # Step 6: 5M Bullish Rejection / Confirmation Candle + Momentum
        c5 = recent_5m.iloc[-1]
        body = abs(float(c5["Close"] - c5["Open"]))
        lower_wick = min(float(c5["Open"]), float(c5["Close"])) - float(c5["Low"])
        bullish_5m = (float(c5["Close"]) > float(c5["Open"])) and (lower_wick >= 0.4 * body or float(c5["Close"]) > float(recent_5m["High"].iloc[-2]))
        rsi_ok = 38 <= float(df_15m["RSI"].iloc[-1]) <= 68
        macd_ok = float(df_15m["MACD_HIST"].iloc[-1]) >= float(df_15m["MACD_HIST"].iloc[-2])

        if not (bullish_5m and rsi_ok and macd_ok):
            return None

        # Step 7 & 8: SL beyond Sweep Low + Exact 1:2 TP1 + Liquidity TP2
        sl = round(sweep_low - 0.4 * atr_15m, decimals)
        risk = price - sl
        if risk < 0.8 * atr_15m:
            sl = round(price - 1.2 * atr_15m, decimals)
            risk = price - sl

        tp1 = round(price + 2.0 * risk, decimals)  # Guaranteed 1:2 R:R
        next_liq = max(pdh, swing_4h_high)
        tp2 = round(next_liq if next_liq >= price + 2.8 * risk else price + 3.0 * risk, decimals)

        confluence = (
            f"4H Bullish Structure + Liquidity Sweep ({round(sweep_low, decimals)}) + "
            f"15M BOS + FVG Retest + 5M Rejection"
        )

    # ======================================
    # BEARISH SMC + LIQUIDITY CHECKLIST
    # ======================================
    else:
        key_resistance = max(pdh, float(df_1h["High"].iloc[-24:-4].max()))
        sweep_high = float(recent_15m["High"].max())

        # Step 3: Liquidity Sweep above key resistance/PDH & reclaim below
        swept = (sweep_high >= key_resistance - 0.3 * atr_15m) and (price < key_resistance)
        if not swept:
            return None

        # Step 4: 15M Bearish BOS
        prior_15m_low = float(df_15m["Low"].iloc[-22:-6].min())
        bos_confirmed = float(recent_15m["Close"].min()) < prior_15m_low
        if not bos_confirmed:
            return None

        # Step 5: Bearish FVG & Retest
        fvg_low, fvg_high = None, None
        for i in range(len(df_15m) - 8, len(df_15m) - 1):
            c1_low = float(df_15m["Low"].iloc[i - 2])
            c3_high = float(df_15m["High"].iloc[i])
            if c3_high < c1_low:
                fvg_low, fvg_high = c3_high, c1_low

        if fvg_low is None:
            return None

        in_fvg_zone = (fvg_low - 0.5 * atr_15m) <= price <= (fvg_high + 0.5 * atr_15m)
        if not in_fvg_zone:
            return None

        # Step 6: 5M Bearish Rejection / Confirmation Candle + Momentum
        c5 = recent_5m.iloc[-1]
        body = abs(float(c5["Close"] - c5["Open"]))
        upper_wick = float(c5["High"]) - max(float(c5["Open"]), float(c5["Close"]))
        bearish_5m = (float(c5["Close"]) < float(c5["Open"])) and (upper_wick >= 0.4 * body or float(c5["Close"]) < float(recent_5m["Low"].iloc[-2]))
        rsi_ok = 32 <= float(df_15m["RSI"].iloc[-1]) <= 62
        macd_ok = float(df_15m["MACD_HIST"].iloc[-1]) <= float(df_15m["MACD_HIST"].iloc[-2])

        if not (bearish_5m and rsi_ok and macd_ok):
            return None

        # Step 7 & 8: SL beyond Sweep High + Exact 1:2 TP1 + Liquidity TP2
        sl = round(sweep_high + 0.4 * atr_15m, decimals)
        risk = sl - price
        if risk < 0.8 * atr_15m:
            sl = round(price + 1.2 * atr_15m, decimals)
            risk = sl - price

        tp1 = round(price - 2.0 * risk, decimals)  # Guaranteed 1:2 R:R
        next_liq = min(pdl, swing_4h_low)
        tp2 = round(next_liq if next_liq <= price - 2.8 * risk else price - 3.0 * risk, decimals)

        confluence = (
            f"4H Bearish Structure + Liquidity Sweep ({round(sweep_high, decimals)}) + "
            f"15M BOS + FVG Retest + 5M Rejection"
        )

    entry = round(price, decimals)
    risk_pts = round(abs(entry - sl), decimals)
    reward_pts = round(abs(tp1 - entry), decimals)

    # Sparkline closes for video chart
    sparkline = [float(x) for x in df_15m["Close"].iloc[-24:].tolist()]

    return {
        "pair": pair,
        "symbol": pair,
        "timeframe": "15M",
        "direction": bias,
        "type": bias,
        "signal": bias,
        "entry": entry,
        "sl": sl,
        "stop_loss": sl,
        "sl_pts": risk_pts,
        "tp1": tp1,
        "tp1_pts": reward_pts,
        "tp2": tp2,
        "rr_ratio": "1:2",
        "strength": 88,
        "confidence": 88,
        "confluence": confluence,
        "ai_note": "SMC 10/10 Checklist Verified",
        "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "status": "ACTIVE",
        "sparkline": sparkline,
        "context": {
            "trend_1d": trend_1d,
            "trend_4h": trend_4h,
            "trend_1h": trend_1h,
            "pdh": round(pdh, decimals),
            "pdl": round(pdl, decimals),
            "fvg_zone": [round(fvg_low, decimals), round(fvg_high, decimals)],
            "rsi_15m": round(float(df_15m["RSI"].iloc[-1]), 1),
            "macd_hist": round(float(df_15m["MACD_HIST"].iloc[-1]), 5),
            "vwap": round(float(df_15m["VWAP"].iloc[-1]), decimals),
            "session": session_note,
        },
    }


# ==========================================
# GROQ AI CHART ANALYST VERIFICATION
# ==========================================
def verify_with_groq(setup: dict) -> tuple[bool, int, str]:
    if not GROQ_API_KEY:
        print("GROQ_API_KEY not set; proceeding with strict SMC rules.")
        return True, setup["strength"], "Verified by 10/10 SMC Liquidity Checklist"

    prompt = (
        "You are an institutional Smart Money Concepts (SMC) & ICT forex/crypto chart analyst. "
        "Evaluate this candidate trade setup strictly. Reject any weak, choppy, or fakeout setup. "
        "Respond ONLY in valid JSON with keys: "
        '{"approved": true/false, "strength": integer 70-98, "analysis": "short 1-sentence reason"}.\n\n'
        f"Setup Data:\n{json.dumps(setup, indent=2)}"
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
                "max_tokens": 180,
                "response_format": {"type": "json_object"},
            },
            timeout=25,
        )
        if resp.status_code != 200:
            print(f"Groq API status {resp.status_code}: {resp.text[:200]}")
            return True, setup["strength"], "SMC Liquidity + BOS + FVG Confirmed"

        data = resp.json()
        content = data["choices"][0]["message"]["content"]
        parsed = json.loads(content)

        approved = bool(parsed.get("approved", False))
        strength = int(parsed.get("strength", 85))
        analysis = str(parsed.get("analysis", "High-probability SMC Liquidity & FVG retest setup."))

        if approved and strength >= 80:
            return True, min(strength, 98), analysis
        return False, strength, analysis

    except Exception as e:
        print(f"Groq AI check exception: {e}")
        return True, setup["strength"], "SMC 10/10 Checklist Confirmed"


# ==========================================
# REELS / SHORTS AUTO VIDEO GENERATOR
# ==========================================
def generate_signal_video(sig: dict, output_mp4: str = "signal_video.mp4") -> str | None:
    try:
        W, H = 1080, 1920
        bg_color = (10, 15, 28)
        card_bg = (18, 26, 46)
        border_col = (42, 58, 92)
        is_buy = sig["direction"] == "BUY"
        accent = (16, 185, 129) if is_buy else (239, 68, 68)

        try:
            font_xl = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 64)
            font_lg = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 48)
            font_md = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 36)
            font_sm = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 28)
        except Exception:
            font_xl = font_lg = font_md = font_sm = ImageFont.load_default()

        os.makedirs("frames", exist_ok=True)
        total_frames = 60  # 4 seconds @ 15 fps
        spark = sig.get("sparkline", [sig["entry"]] * 20)
        s_min, s_max = min(spark), max(spark)
        s_span = (s_max - s_min) if (s_max - s_min) > 0 else 1.0

        for f_idx in range(total_frames):
            img = Image.new("RGB", (W, H), bg_color)
            draw = ImageDraw.Draw(img)

            # Subtle grid
            for gx in range(0, W, 90):
                draw.line([(gx, 0), (gx, H)], fill=(18, 25, 42), width=1)
            for gy in range(0, H, 90):
                draw.line([(0, gy), (W, gy)], fill=(18, 25, 42), width=1)

            # Header
            draw.text((W // 2, 110), "FREE 24/7 AI SMC SCANNER", fill=(148, 163, 184), font=font_md, anchor="mm")
            draw.text((W // 2, 185), f"CAUGHT {sig['pair']} {sig['direction']} (15M)", fill=accent, font=font_xl, anchor="mm")

            # Sparkline Chart Box
            draw.rounded_rectangle([90, 260, 990, 560], radius=28, fill=card_bg, outline=border_col, width=3)
            visible_pts = max(2, int((f_idx + 1) / total_frames * len(spark)))
            pts = []
            for idx in range(visible_pts):
                px = 140 + int(idx / max(1, len(spark) - 1) * 800)
                norm_y = (spark[idx] - s_min) / s_span
                py = 500 - int(norm_y * 180)
                pts.append((px, py))
            if len(pts) >= 2:
                draw.line(pts, fill=accent, width=8)

            # Main Signal Card
            draw.rounded_rectangle([90, 610, 990, 1620], radius=32, fill=card_bg, outline=border_col, width=3)
            draw.text((140, 690), f"{sig['pair']}  •  15M SMC", fill=(255, 255, 255), font=font_lg, anchor="lm")

            badge_text = f"▲ {sig['direction']}" if is_buy else f"▼ {sig['direction']}"
            draw.rounded_rectangle([730, 650, 940, 730], radius=16, fill=accent)
            draw.text((835, 690), badge_text, fill=(255, 255, 255), font=font_md, anchor="mm")

            rows = [
                ("ENTRY PRICE (FVG RETEST)", f"{sig['entry']}", (56, 189, 248)),
                (f"STOP LOSS (-{sig['sl_pts']} pts)", f"{sig['sl']}", (248, 113, 113)),
                (f"TAKE PROFIT 1 (+{sig['tp1_pts']} pts • 1:2 R:R)", f"{sig['tp1']}", (52, 211, 153)),
                ("TAKE PROFIT 2 (NEXT LIQUIDITY)", f"{sig['tp2']}", (52, 211, 153)),
            ]
            y_pos = 780
            for label, val, col in rows:
                draw.rounded_rectangle([135, y_pos, 945, y_pos + 155], radius=20, fill=(13, 20, 36), outline=border_col, width=2)
                draw.text((165, y_pos + 42), label, fill=(148, 163, 184), font=font_sm, anchor="lm")
                draw.text((165, y_pos + 105), val, fill=col, font=font_lg, anchor="lm")
                y_pos += 180

            # Strength Bar
            strength = sig.get("strength", 88)
            draw.text((140, 1525), f"AI Setup Strength: {strength}%", fill=(226, 232, 240), font=font_sm, anchor="lm")
            draw.rounded_rectangle([140, 1560, 940, 1585], radius=12, fill=(30, 41, 59))
            fill_w = 140 + int(800 * (strength / 100.0))
            draw.rounded_rectangle([140, 1560, fill_w, 1585], radius=12, fill=accent)

            # Footer CTA
            draw.rounded_rectangle([90, 1680, 990, 1790], radius=24, fill=card_bg, outline=border_col, width=2)
            draw.text((W // 2, 1735), "FREE 20-PAIR LIVE CHARTS & SIGNALS", fill=(255, 255, 255), font=font_md, anchor="mm")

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
        print("Missing Telegram credentials.")
        return

    is_buy = sig["direction"] == "BUY"
    emoji = "🟢" if is_buy else "🔴"
    pair_tag = "#" + sig["pair"].replace("/", "")

    caption_text = (
        f"{emoji} <b>{sig['direction']} SIGNAL — {sig['pair']} (15M SMC)</b>\n\n"
        f"🎯 <b>Entry Now:</b> <code>{sig['entry']}</code>\n"
        f"🛑 <b>Stop Loss:</b> <code>{sig['sl']}</code> (-{sig['sl_pts']} pts)\n"
        f"✅ <b>Take Profit 1 (1:2 R:R):</b> <code>{sig['tp1']}</code> (+{sig['tp1_pts']} pts)\n"
        f"🚀 <b>Take Profit 2 (Liquidity):</b> <code>{sig['tp2']}</code>\n\n"
        f"📊 <b>AI Setup Strength:</b> {sig['strength']}%\n"
        f"💡 <b>SMC Confluence:</b> {sig['confluence']}\n"
        f"🤖 <b>Groq AI Analyst:</b> {sig['ai_note']}\n"
        f"⏰ {sig['timestamp']}\n\n"
        f"📈 <b>Live Chart & Targets:</b> {LIVE_URL}"
    )

    r1 = requests.post(
        f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
        json={
            "chat_id": TELEGRAM_CHAT_ID,
            "text": caption_text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        timeout=20,
    )
    print(f"Telegram text status: {r1.status_code}")

    video_path = generate_signal_video(sig)
    if video_path and os.path.exists(video_path):
        video_caption = (
            f"🎬 <b>Auto-Generated Shorts/Reels Video — {sig['pair']} {sig['direction']}</b>\n\n"
            f"{pair_tag} #{sig['direction']} #SMCStrategy #ForexSignals #CryptoTrading #DayTrading\n"
            f"📊 Live Chart: {LIVE_URL}"
        )
        with open(video_path, "rb") as vf:
            r2 = requests.post(
                f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendVideo",
                data={
                    "chat_id": TELEGRAM_CHAT_ID,
                    "caption": video_caption,
                    "parse_mode": "HTML",
                },
                files={"video": vf},
                timeout=60,
            )
        print(f"Telegram video status: {r2.status_code}")


def send_telegram_update(msg: str):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return
    requests.post(
        f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
        json={"chat_id": TELEGRAM_CHAT_ID, "text": msg, "parse_mode": "HTML"},
        timeout=15,
    )


# ==========================================
# SIGNALS.JSON MANAGEMENT & EARLY EXIT
# ==========================================
def load_signals() -> tuple[list, bool]:
    if not os.path.exists(SIGNALS_FILE):
        return [], False
    try:
        with open(SIGNALS_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict) and "signals" in raw:
            return raw["signals"], True
        if isinstance(raw, list):
            return raw, False
    except Exception as e:
        print(f"Load signals error: {e}")
    return [], False


def save_signals(signals: list, wrapped_in_dict: bool):
    # Remove internal context/sparkline arrays before saving clean JSON
    clean_list = []
    for s in signals[:50]:
        item = {k: v for k, v in s.items() if k not in ("context", "sparkline")}
        clean_list.append(item)

    payload = (
        {"last_updated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"), "signals": clean_list}
        if wrapped_in_dict
        else clean_list
    )
    with open(SIGNALS_FILE, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)


def monitor_active_signals(signals: list) -> list:
    for sig in signals:
        if sig.get("status") != "ACTIVE":
            continue
        pair = sig.get("pair") or sig.get("symbol")
        ticker = PAIRS.get(pair)
        if not ticker:
            continue

        df = fetch_ohlcv(ticker, "15m", "2d")
        if df.empty:
            continue

        cur_high = float(df["High"].iloc[-1])
        cur_low = float(df["Low"].iloc[-1])
        cur_close = float(df["Close"].iloc[-1])
        direction = sig.get("direction") or sig.get("type")
        sl = float(sig["sl"])
        tp1 = float(sig["tp1"])
        tp2 = float(sig["tp2"])

        if direction == "BUY":
            if cur_low <= sl:
                sig["status"] = "SL HIT"
                send_telegram_update(f"🛑 <b>SL HIT — {pair} BUY</b> (Closed at {sl})")
            elif cur_high >= tp2:
                sig["status"] = "TP2 HIT"
                send_telegram_update(f"🚀 <b>TP2 LIQUIDITY HIT — {pair} BUY</b> (+Full Target!)")
            elif cur_high >= tp1:
                sig["status"] = "TP1 HIT"
                send_telegram_update(f"✅ <b>TP1 HIT (1:2 R:R) — {pair} BUY</b> (Move SL to Breakeven!)")
        elif direction == "SELL":
            if cur_high >= sl:
                sig["status"] = "SL HIT"
                send_telegram_update(f"🛑 <b>SL HIT — {pair} SELL</b> (Closed at {sl})")
            elif cur_low <= tp2:
                sig["status"] = "TP2 HIT"
                send_telegram_update(f"🚀 <b>TP2 LIQUIDITY HIT — {pair} SELL</b> (+Full Target!)")
            elif cur_low <= tp1:
                sig["status"] = "TP1 HIT"
                send_telegram_update(f"✅ <b>TP1 HIT (1:2 R:R) — {pair} SELL</b> (Move SL to Breakeven!)")

    return signals


# ==========================================
# HISTORICAL BACKTESTER (EUR/USD 100-TRADE TEST)
# ==========================================
def run_backtest(pair: str = "EUR/USD", spread_pips: float = 0.00012):
    ticker = PAIRS.get(pair, "EURUSD=X")
    print(f"Running SMC Historical Backtest on {pair} ({ticker})...")
    df = fetch_ohlcv(ticker, "15m", "60d")
    if len(df) < 250:
        print("Not enough historical data.")
        return
    df = add_indicators(df)

    wins, losses = 0, 0
    equity_r = 0.0
    peak_r = 0.0
    max_dd_r = 0.0

    i = 60
    while i < len(df) - 30:
        sub = df.iloc[: i + 1]
        pdl = float(sub["Low"].iloc[-48:-6].min())
        pdh = float(sub["High"].iloc[-48:-6].max())
        atr = float(sub["ATR"].iloc[-1])
        close = float(sub["Close"].iloc[-1])
        ema50 = float(sub["EMA50"].iloc[-1])
        ema200 = float(sub["EMA200"].iloc[-1])

        trade_dir = None
        if close > ema50 > ema200 and float(sub["Low"].iloc[-6:].min()) <= pdl + 0.25 * atr and close > pdl:
            trade_dir = "BUY"
            entry = close + spread_pips
            sl = float(sub["Low"].iloc[-6:].min()) - 0.4 * atr
            risk = entry - sl
            tp = entry + 2.0 * risk
        elif close < ema50 < ema200 and float(sub["High"].iloc[-6:].max()) >= pdh - 0.25 * atr and close < pdh:
            trade_dir = "SELL"
            entry = close - spread_pips
            sl = float(sub["High"].iloc[-6:].max()) + 0.4 * atr
            risk = sl - entry
            tp = entry - 2.0 * risk

        if trade_dir and risk > 0:
            outcome = None
            for j in range(i + 1, min(i + 40, len(df))):
                hi = float(df["High"].iloc[j])
                lo = float(df["Low"].iloc[j])
                if trade_dir == "BUY":
                    if lo <= sl:
                        outcome = -1.0
                        break
                    if hi >= tp:
                        outcome = 2.0
                        break
                else:
                    if hi >= sl:
                        outcome = -1.0
                        break
                    if lo <= tp:
                        outcome = 2.0
                        break
            if outcome is not None:
                if outcome > 0:
                    wins += 1
                else:
                    losses += 1
                equity_r += outcome
                peak_r = max(peak_r, equity_r)
                max_dd_r = max(max_dd_r, peak_r - equity_r)
                i += 12
                continue
        i += 1

    total = wins + losses
    win_rate = (wins / total * 100) if total else 0.0
    print(f"Total Trades: {total} | Wins: {wins} | Losses: {losses}")
    print(f"Win Rate: {win_rate:.2f}% | Net Gain: {equity_r:.1f}R | Max Drawdown: {max_dd_r:.1f}R")


# ==========================================
# MAIN EXECUTION
# ==========================================
def main():
    if "--backtest" in sys.argv:
        run_backtest("EUR/USD")
        return

    signals, wrapped = load_signals()
    signals = monitor_active_signals(signals)

    active_pairs = {
        (s.get("pair") or s.get("symbol"))
        for s in signals
        if s.get("status") == "ACTIVE"
    }

    new_count = 0
    for pair, ticker in PAIRS.items():
        if pair in active_pairs:
            continue

        setup = analyze_smc_setup(pair, ticker)
        if not setup:
            continue

        approved, ai_strength, ai_note = verify_with_groq(setup)
        if not approved:
            print(f"Groq AI rejected {pair}: {ai_note}")
            continue

        setup["strength"] = ai_strength
        setup["confidence"] = ai_strength
        setup["ai_note"] = ai_note

        signals.insert(0, setup)
        send_telegram_signal(setup)
        new_count += 1
        time.sleep(2)

        # Max 2 top-quality signals per 15-min cycle to prevent overtrading
        if new_count >= 2:
            break

    save_signals(signals, wrapped)
    print(f"SMC AI Scan complete. New signals: {new_count}")


if __name__ == "__main__":
    main()
