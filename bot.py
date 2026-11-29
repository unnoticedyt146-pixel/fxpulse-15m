import html
import json
import os
from datetime import datetime, timezone
from pathlib import Path
import pandas as pd
import requests
import yfinance as yf

# ==========================================
# CONFIGURATION (GitHub Secrets Theke Nibe)
# ==========================================
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "@FXPulse15MSignals").strip()
SITE_URL = "https://fxpulse-15m.pages.dev"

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
        print("[Telegram Skip] Token set kora hoyni.")
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    try:
        r = requests.post(url, json=payload, timeout=15)
        print("Telegram status:", r.status_code)
        if r.status_code != 200:
            print("Telegram response:", r.text)
    except Exception as e:
        print("Telegram error:", e)


def send_whatsapp(text):
    if not WHATSAPP_PHONE or not WHATSAPP_APIKEY:
        return
    url = "https://api.callmebot.com/whatsapp.php"
    params = {"phone": WHATSAPP_PHONE, "text": text, "apikey": WHATSAPP_APIKEY}
    try:
        requests.get(url, params=params, timeout=15)
    except Exception as e:
        print("WhatsApp error:", e)


def compute_indicators(df):
    close = df["Close"]
    high = df["High"]
    low = df["Low"]

    df["ema20"] = close.ewm(span=20, adjust=False).mean()
    df["ema50"] = close.ewm(span=50, adjust=False).mean()
    df["ema200"] = close.ewm(span=200, adjust=False).mean()

    # RSI 14
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rs = gain / loss.replace(0, 1e-10)
    df["rsi"] = 100 - (100 / (1 + rs))

    # ATR 14
    tr = pd.concat([
        high - low,
        (high - close.shift()).abs(),
        (low - close.shift()).abs(),
    ], axis=1).max(axis=1)
    df["atr"] = tr.ewm(alpha=1 / 14, adjust=False).mean()
    return df


def check_active_targets(signals, pair_name, latest_high, latest_low):
    for sig in signals:
        if sig["pair"] != pair_name or sig["status"] != "ACTIVE":
            continue
        if sig["type"] == "BUY":
            if latest_low <= sig["sl"]:
                sig["status"] = "SL HIT"
            elif latest_high >= sig["tp2"]:
                sig["status"] = "TP2 HIT"
            elif latest_high >= sig["tp1"]:
                sig["status"] = "TP1 HIT"
        elif sig["type"] == "SELL":
            if latest_high >= sig["sl"]:
                sig["status"] = "SL HIT"
            elif latest_low <= sig["tp2"]:
                sig["status"] = "TP2 HIT"
            elif latest_low <= sig["tp1"]:
                sig["status"] = "TP1 HIT"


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

    # Last closed candle = -2, previous closed = -3
    c_prev = df.iloc[-3]
    c_curr = df.iloc[-2]
    candle_time = str(df.index[-2])

    # Update active trade status first
    check_active_targets(existing_signals, pair_name, float(c_curr["High"]), float(c_curr["Low"]))

    # Prevent duplicate signal on the same candle
    for s in existing_signals:
        if s["pair"] == pair_name and s["candle_time"] == candle_time:
            return None

    now_utc = datetime.now(timezone.utc)
    is_crypto = cfg.get("is_crypto", False)

    # Crypto runs 24/7; Forex, Metals & Indices run Mon-Fri during London + NY sessions (07:00 - 20:00 UTC)
    if not is_crypto:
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

    # BUY SETUP: Strong Uptrend + EMA20 Pullback Bounce + Bullish Close + RSI Momentum
    if close > ema200 and ema50 > ema200:
        pulled_back = float(c_prev["Low"]) <= float(c_prev["ema20"]) + (atr * 0.2)
        bullish_close = close > open_p and close > ema20
        if pulled_back and bullish_close and 42 <= rsi <= 65:
            signal_type = "BUY"
            reason = "Uptrend (EMA 50 > 200) + EMA20 Pullback Bounce + RSI Momentum"
            confidence = min(91, int(80 + (rsi - 42) * 0.45))

    # SELL SETUP: Strong Downtrend + EMA20 Rejection + Bearish Close + RSI Momentum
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

    # Keep latest 60 signals
    db["signals"] = signals[:60]
    save_signals(db)
    print(f"Scan complete. New signals: {new_count}")


if __name__ == "__main__":
    main()
