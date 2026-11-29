import html
import json
import math
import os
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests
import yfinance as yf
from PIL import Image, ImageDraw, ImageFont

# ==========================================
# CONFIGURATION (GitHub Secrets Theke Nibe)
# ==========================================
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "@FXPulse15MSignals").strip()
SITE_URL = "https://fxpulse15m.pages.dev"

# Optional: Free Personal WhatsApp Alert (CallMeBot)
WHATSAPP_PHONE = os.getenv("WHATSAPP_PHONE", "").strip()
WHATSAPP_APIKEY = os.getenv("WHATSAPP_APIKEY", "").strip()

SIGNALS_FILE = Path("signals.json")

PAIRS = {
    # Crypto (24/7)
    "BTC/USD": {"ticker": "BTC-USD",  "pip": 1.0,    "digits": 2, "is_crypto": True,  "is_index": False},
    "ETH/USD": {"ticker": "ETH-USD",  "pip": 0.10,   "digits": 2, "is_crypto": True,  "is_index": False},
    "SOL/USD": {"ticker": "SOL-USD",  "pip": 0.01,   "digits": 2, "is_crypto": True,  "is_index": False},
    "XRP/USD": {"ticker": "XRP-USD",  "pip": 0.0001, "digits": 4, "is_crypto": True,  "is_index": False},
    "BNB/USD": {"ticker": "BNB-USD",  "pip": 0.10,   "digits": 2, "is_crypto": True,  "is_index": False},

    # Metals & Indices (Mon-Fri London/NY)
    "XAU/USD": {"ticker": "GC=F",     "pip": 0.10,   "digits": 2, "is_crypto": False, "is_index": False},
    "XAG/USD": {"ticker": "SI=F",     "pip": 0.01,   "digits": 3, "is_crypto": False, "is_index": False},
    "NAS100":  {"ticker": "NQ=F",     "pip": 1.0,    "digits": 2, "is_crypto": False, "is_index": True},
    "US30":    {"ticker": "YM=F",     "pip": 1.0,    "digits": 2, "is_crypto": False, "is_index": True},

    # Forex Majors & Crosses (Mon-Fri London/NY)
    "EUR/USD": {"ticker": "EURUSD=X", "pip": 0.0001, "digits": 5, "is_crypto": False, "is_index": False},
    "GBP/USD": {"ticker": "GBPUSD=X", "pip": 0.0001, "digits": 5, "is_crypto": False, "is_index": False},
    "USD/JPY": {"ticker": "USDJPY=X", "pip": 0.01,   "digits": 3, "is_crypto": False, "is_index": False},
    "AUD/USD": {"ticker": "AUDUSD=X", "pip": 0.0001, "digits": 5, "is_crypto": False, "is_index": False},
    "USD/CAD": {"ticker": "USDCAD=X", "pip": 0.0001, "digits": 5, "is_crypto": False, "is_index": False},
    "GBP/JPY": {"ticker": "GBPJPY=X", "pip": 0.01,   "digits": 3, "is_crypto": False, "is_index": False},
    "EUR/JPY": {"ticker": "EURJPY=X", "pip": 0.01,   "digits": 3, "is_crypto": False, "is_index": False},
    "USD/CHF": {"ticker": "USDCHF=X", "pip": 0.0001, "digits": 5, "is_crypto": False, "is_index": False},
    "NZD/USD": {"ticker": "NZDUSD=X", "pip": 0.0001, "digits": 5, "is_crypto": False, "is_index": False},
    "EUR/GBP": {"ticker": "EURGBP=X", "pip": 0.0001, "digits": 5, "is_crypto": False, "is_index": False},
    "AUD/JPY": {"ticker": "AUDJPY=X", "pip": 0.01,   "digits": 3, "is_crypto": False, "is_index": False},
}


def load_signals():
    if SIGNALS_FILE.exists():
        try:
            data = json.loads(SIGNALS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("updated_at", "")
                data.setdefault("signals", [])
                return data
        except Exception:
            pass
    return {"updated_at": "", "signals": []}


def save_signals(data):
    data["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    SIGNALS_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


def send_telegram(text):
    if not TELEGRAM_BOT_TOKEN or "YOUR_" in TELEGRAM_BOT_TOKEN:
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    try:
        requests.post(url, json=payload, timeout=15)
    except Exception as e:
        print("Telegram error:", e)


def send_telegram_video(video_path, caption):
    if not TELEGRAM_BOT_TOKEN or "YOUR_" in TELEGRAM_BOT_TOKEN:
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendVideo"
    try:
        with open(video_path, "rb") as vf:
            files = {"video": (os.path.basename(video_path), vf, "video/mp4")}
            data = {
                "chat_id": TELEGRAM_CHAT_ID,
                "caption": caption,
                "parse_mode": "HTML",
                "supports_streaming": "true",
            }
            r = requests.post(url, data=data, files=files, timeout=45)
            print("Telegram video status:", r.status_code)
    except Exception as e:
        print("Telegram video error:", e)


def send_whatsapp(text):
    if not WHATSAPP_PHONE or not WHATSAPP_APIKEY:
        return
    url = "https://api.callmebot.com/whatsapp.php"
    params = {"phone": WHATSAPP_PHONE, "text": text, "apikey": WHATSAPP_APIKEY}
    try:
        requests.get(url, params=params, timeout=15)
    except Exception as e:
        print("WhatsApp error:", e)


def load_font(size, bold=True):
    paths = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ]
    for p in paths:
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def generate_and_send_reel(sig, cfg, is_tp_hit=False):
    """Generates a 1080x1920 8-second MP4 vertical video and sends it to Telegram."""
    if shutil.which("ffmpeg") is None:
        print("FFmpeg not installed; skipping auto-video.")
        return

    tmp_dir = tempfile.mkdtemp(prefix="fxreel_")
    try:
        W, H = 1080, 1920
        total_frames = 80  # 8 seconds @ 10 fps
        is_buy = sig["type"] == "BUY"
        main_col = (16, 185, 129) if is_buy else (239, 68, 68)
        cyan = (56, 189, 248)
        unit = "pts" if (cfg.get("is_crypto") or cfg.get("is_index")) else "pips"

        f_badge = load_font(28, True)
        f_head = load_font(50, True)
        f_pair = load_font(56, True)
        f_dir = load_font(38, True)
        f_lbl = load_font(25, True)
        f_val = load_font(46, True)
        f_cta1 = load_font(36, True)
        f_cta2 = load_font(32, True)

        for idx in range(total_frames):
            prog = idx / float(total_frames - 1)
            img = Image.new("RGB", (W, H), (7, 11, 20))
            draw = ImageDraw.Draw(img)

            # Subtle Grid
            for gx in range(0, W, 90):
                draw.line([(gx, 0), (gx, H)], fill=(15, 25, 42), width=2)
            for gy in range(0, H, 90):
                draw.line([(0, gy), (W, gy)], fill=(15, 25, 42), width=2)

            # Top Brand Pill
            draw.rounded_rectangle([290, 95, 790, 155], radius=30, fill=(15, 23, 42), outline=cyan, width=3)
            draw.text((W // 2, 125), "FXPULSE 15M AI TERMINAL", fill=cyan, font=f_badge, anchor="mm")

            # Headline
            if is_tp_hit:
                h1 = f"{sig['status']} (+{sig['pips_tp1']} {unit.upper()})!"
                h2 = f"{sig['pair']} 15M TARGET SMASHED"
            else:
                h1 = "FREE 24/7 AI SCANNER"
                h2 = f"CAUGHT {sig['pair']} {sig['type']} (15M)"

            draw.text((W // 2, 230), h1, fill=(255, 255, 255), font=f_head, anchor="mm")
            draw.text((W // 2, 295), h2, fill=main_col, font=f_head, anchor="mm")

            # Animated Trend Wave Box
            draw.rounded_rectangle([70, 355, W - 70, 620], radius=26, fill=(11, 18, 34), outline=(30, 41, 59), width=3)
            pts = []
            max_x = int(110 + (W - 220) * min(1.0, 0.25 + prog * 0.75))
            for x in range(110, max_x, 16):
                norm = (x - 110) / float(W - 220)
                trend = (1 - norm) * 160 if is_buy else norm * 160
                wave = math.sin(norm * 10 + prog * 8) * 18
                pts.append((x, int(410 + trend + wave)))
            if len(pts) > 1:
                draw.line(pts, fill=main_col, width=7)

            # Main Signal Card
            cy = 655
            draw.rounded_rectangle([70, cy, W - 70, cy + 885], radius=32, fill=(15, 23, 42), outline=(51, 65, 85), width=3)
            draw.text((120, cy + 75), f"{sig['pair']}  •  15M", fill=(248, 250, 252), font=f_pair, anchor="lm")

            draw.rounded_rectangle([W - 320, cy + 35, W - 115, cy + 115], radius=18, fill=(20, 35, 35) if is_buy else (45, 20, 25), outline=main_col, width=3)
            draw.text((W - 217, cy + 75), f"{'▲ BUY' if is_buy else '▼ SELL'}", fill=main_col, font=f_dir, anchor="mm")

            boxes = [
                ("ENTRY PRICE", str(sig["entry"]), cyan, 0.05),
                (f"STOP LOSS (-{sig['pips_sl']} {unit})", str(sig["sl"]), (239, 68, 68), 0.18),
                (f"TAKE PROFIT 1 (+{sig['pips_tp1']} {unit})", str(sig["tp1"]), (16, 185, 129), 0.31),
                ("TAKE PROFIT 2 (1:3 R:R)", str(sig["tp2"]), (16, 185, 129), 0.44),
            ]

            for bi, (lbl, val, bcol, delay) in enumerate(boxes):
                if prog < delay:
                    continue
                by = cy + 150 + bi * 155
                draw.rounded_rectangle([115, by, W - 115, by + 132], radius=20, fill=(9, 15, 29), outline=bcol, width=3)
                draw.text((150, by + 38), lbl, fill=(148, 163, 184), font=f_lbl, anchor="lm")
                draw.text((150, by + 92), val, fill=bcol, font=f_val, anchor="lm")

            # Strength Bar
            bar_y = cy + 790
            draw.text((120, bar_y), f"Setup Strength: {sig['confidence']}%", fill=(203, 213, 225), font=f_lbl, anchor="lm")
            draw.rounded_rectangle([120, bar_y + 25, W - 120, bar_y + 47], radius=11, fill=(30, 41, 59))
            fill_w = int((W - 240) * (sig["confidence"] / 100.0) * min(1.0, prog * 1.6))
            if fill_w > 22:
                draw.rounded_rectangle([120, bar_y + 25, 120 + fill_w, bar_y + 47], radius=11, fill=main_col)

            # Bottom CTA
            draw.rounded_rectangle([70, 1580, W - 70, 1810], radius=28, fill=(12, 28, 46), outline=cyan, width=3)
            draw.text((W // 2, 1635), "FREE 20-PAIR LIVE CHARTS & SIGNALS", fill=(255, 255, 255), font=f_cta1, anchor="mm")
            draw.text((W // 2, 1695), "fxpulse15m.pages.dev", fill=cyan, font=f_cta1, anchor="mm")
            draw.text((W // 2, 1755), "Telegram: @FXPulse15MSignals", fill=(16, 185, 129), font=f_cta2, anchor="mm")

            img.save(os.path.join(tmp_dir, f"frame_{idx:03d}.png"))

        out_mp4 = os.path.join(tmp_dir, f"FXPulse_{sig['pair'].replace('/', '_')}.mp4")
        cmd = [
            "ffmpeg", "-y",
            "-framerate", "10",
            "-i", os.path.join(tmp_dir, "frame_%03d.png"),
            "-f", "lavfi", "-i", "sine=frequency=130:duration=8",
            "-filter:a", "volume=0.06",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
            "-c:a", "aac", "-shortest", out_mp4,
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        tag = sig["pair"].replace("/", "")
        cap_title = (
            f"✅ <b>{sig['pair']} {sig['status']} (+{sig['pips_tp1']} {unit})!</b>"
            if is_tp_hit else
            f"🎬 <b>Auto-Generated Shorts/Reels Video — {sig['pair']} {sig['type']}</b>"
        )
        caption = (
            f"{cap_title}\n\n"
            f"#{tag} #TradingSignals #CryptoTrading #ForexSignals #DayTrading\n"
            f"📊 Live Chart: {SITE_URL}"
        )
        send_telegram_video(out_mp4, caption)
    except Exception as e:
        print("Auto-reel error:", e)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def compute_indicators(df):
    close = df["Close"]
    high = df["High"]
    low = df["Low"]

    df["ema20"] = close.ewm(span=20, adjust=False).mean()
    df["ema50"] = close.ewm(span=50, adjust=False).mean()
    df["ema200"] = close.ewm(span=200, adjust=False).mean()

    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rs = gain / loss.replace(0, 1e-10)
    df["rsi"] = 100 - (100 / (1 + rs))

    tr = pd.concat([
        high - low,
        (high - close.shift()).abs(),
        (low - close.shift()).abs(),
    ], axis=1).max(axis=1)
    df["atr"] = tr.ewm(alpha=1 / 14, adjust=False).mean()
    return df


def check_active_targets(signals, pair_name, cfg, latest_high, latest_low):
    for sig in signals:
        if sig["pair"] != pair_name or sig["status"] != "ACTIVE":
            continue
        hit_tp = False
        if sig["type"] == "BUY":
            if latest_low <= sig["sl"]:
                sig["status"] = "SL HIT"
            elif latest_high >= sig["tp2"]:
                sig["status"] = "TP2 HIT"
                hit_tp = True
            elif latest_high >= sig["tp1"]:
                sig["status"] = "TP1 HIT"
                hit_tp = True
        elif sig["type"] == "SELL":
            if latest_high >= sig["sl"]:
                sig["status"] = "SL HIT"
            elif latest_low <= sig["tp2"]:
                sig["status"] = "TP2 HIT"
                hit_tp = True
            elif latest_low <= sig["tp1"]:
                sig["status"] = "TP1 HIT"
                hit_tp = True

        if hit_tp:
            generate_and_send_reel(sig, cfg, is_tp_hit=True)


def analyze_pair(pair_name, cfg, existing_signals):
    df = yf.download(cfg["ticker"], period="7d", interval="15m", progress=False)
    if df is None or len(df) < 210:
        return None

    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)

    df = df.dropna(subset=["Open", "High", "Low", "Close"]).copy()
    if len(df) < 210:
        return None

    df = compute_indicators(df)

    c_prev = df.iloc[-3]
    c_curr = df.iloc[-2]
    candle_time = str(df.index[-2])

    check_active_targets(existing_signals, pair_name, cfg, float(c_curr["High"]), float(c_curr["Low"]))

    for s in existing_signals:
        if s["pair"] == pair_name and s["candle_time"] == candle_time:
            return None

    now_utc = datetime.now(timezone.utc)
    if not cfg.get("is_crypto", False):
        if now_utc.weekday() >= 5 or not (7 <= now_utc.hour <= 20):
            return None

    close = float(c_curr["Close"])
    open_p = float(c_curr["Open"])
    ema20 = float(c_curr["ema20"])
    ema50 = float(c_curr["ema50"])
    ema200 = float(c_curr["ema200"])
    rsi = float(c_curr["rsi"])
    atr = float(c_curr["atr"])
    digits = cfg["digits"]
    pip = cfg["pip"]

    signal_type = None
    reason = ""
    confidence = 82

    if close > ema200 and ema50 > ema200:
        pulled_back = float(c_prev["Low"]) <= float(c_prev["ema20"]) + (atr * 0.2)
        bullish_close = close > open_p and close > ema20
        if pulled_back and bullish_close and 42 <= rsi <= 65:
            signal_type = "BUY"
            reason = "Uptrend (EMA 50 > 200) + EMA20 Pullback Bounce + RSI Momentum"
            confidence = min(91, int(80 + (rsi - 42) * 0.45))

    elif close < ema200 and ema50 < ema200:
        pulled_back = float(c_prev["High"]) >= float(c_prev["ema20"]) - (atr * 0.2)
        bearish_close = close < open_p and close < ema20
        if pulled_back and bearish_close and 35 <= rsi <= 58:
            signal_type = "SELL"
            reason = "Downtrend (EMA 50 < 200) + EMA20 Rejection + RSI Momentum"
            confidence = min(91, int(80 + (58 - rsi) * 0.45))

    if not signal_type:
        return None

    sl_dist = max(atr * 1.5, pip * 10)
    if signal_type == "BUY":
        entry = round(close, digits)
        sl = round(entry - sl_dist, digits)
        tp1 = round(entry + sl_dist * 2.0, digits)
        tp2 = round(entry + sl_dist * 3.0, digits)
    else:
        entry = round(close, digits)
        sl = round(entry + sl_dist, digits)
        tp1 = round(entry - sl_dist * 2.0, digits)
        tp2 = round(entry - sl_dist * 3.0, digits)

    pips_sl = round(sl_dist / pip, 1)
    pips_tp1 = round((sl_dist * 2.0) / pip, 1)

    return {
        "id": f"{pair_name.replace('/', '')}_{int(now_utc.timestamp())}",
        "pair": pair_name,
        "timeframe": "15M",
        "type": signal_type,
        "entry": entry,
        "sl": sl,
        "tp1": tp1,
        "tp2": tp2,
        "pips_sl": pips_sl,
        "pips_tp1": pips_tp1,
        "confidence": confidence,
        "reason": reason,
        "status": "ACTIVE",
        "candle_time": candle_time,
        "created_at": now_utc.strftime("%Y-%m-%d %H:%M UTC"),
    }


def main():
    db = load_signals()
    signals = db.get("signals", [])
    new_count = 0

    for pair_name, cfg in PAIRS.items():
        try:
            sig = analyze_pair(pair_name, cfg, signals)
            if sig:
                signals.insert(0, sig)
                new_count += 1
                emoji = "🟢 BUY" if sig["type"] == "BUY" else "🔴 SELL"
                unit = "pts" if (cfg.get("is_crypto") or cfg.get("is_index")) else "pips"
                safe_reason = html.escape(sig["reason"])
                msg = (
                    f"<b>{emoji} SIGNAL — {sig['pair']} (15M)</b>\n\n"
                    f"🎯 <b>Entry Now:</b> <code>{sig['entry']}</code>\n"
                    f"🛑 <b>Stop Loss:</b> <code>{sig['sl']}</code> (-{sig['pips_sl']} {unit})\n"
                    f"✅ <b>Take Profit 1:</b> <code>{sig['tp1']}</code> (+{sig['pips_tp1']} {unit})\n"
                    f"🚀 <b>Take Profit 2:</b> <code>{sig['tp2']}</code>\n\n"
                    f"📊 <b>Setup Strength:</b> {sig['confidence']}%\n"
                    f"💡 <b>Confluence:</b> {safe_reason}\n"
                    f"⏰ {sig['created_at']}\n\n"
                    f"📈 <b>Live 15M Chart &amp; Targets:</b> {SITE_URL}"
                )
                send_telegram(msg)
                generate_and_send_reel(sig, cfg, is_tp_hit=False)

                clean_wa = (
                    msg.replace("<b>", "*")
                    .replace("</b>", "*")
                    .replace("<code>", "")
                    .replace("</code>", "")
                    .replace("&amp;", "&")
                )
                send_whatsapp(clean_wa)
        except Exception as e:
            print(f"Error scanning {pair_name}: {e}")

    db["signals"] = signals[:60]
    save_signals(db)
    print(f"Scan complete. New signals: {new_count}")


if __name__ == "__main__":
    main()
