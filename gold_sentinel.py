import os
import json
import math
import urllib.request
import urllib.parse
from datetime import datetime, timezone, timedelta

# ==================== CONFIGURATION ====================
TWELVE_DATA_API_KEY = os.environ.get("TWELVE_DATA_API_KEY", "").strip()
TELEGRAM_BOT_TOKEN  = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID    = os.environ.get("TELEGRAM_CHAT_ID", "").strip()

SYMBOL          = "XAU/USD"
BREAKOUT_BUFFER = 0.25

# ==================== HTTP HELPERS ====================
def http_get_json(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))

def send_telegram(message: str):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("Telegram credentials missing!")
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message,
        "parse_mode": "HTML"
    }
    data = urllib.parse.urlencode(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            print("Telegram response:", resp.status)
    except urllib.error.HTTPError as e:
        err_msg = e.read().decode("utf-8")
        print(f"Telegram HTTP Error {e.code}: {err_msg}")
        # HTML ট্যাগে কোনো ভুল হলে সরাসরি প্লেইন টেক্সট হিসেবে পাঠানো
        payload.pop("parse_mode", None)
        data_plain = urllib.parse.urlencode(payload).encode("utf-8")
        req_plain = urllib.request.Request(url, data=data_plain, method="POST")
        with urllib.request.urlopen(req_plain, timeout=15) as resp_plain:
            print("Sent without HTML parse_mode:", resp_plain.status)

# ==================== DATA FETCHING ====================
def fetch_candles(interval: str, outputsize: int = 100):
    url = (
        f"https://api.twelvedata.com/time_series"
        f"?symbol={urllib.parse.quote(SYMBOL)}"
        f"&interval={interval}&outputsize={outputsize}&apikey={TWELVE_DATA_API_KEY}"
    )
    data = http_get_json(url)
    if "values" not in data:
        raise RuntimeError(f"{interval} fetch error: {data.get('message', data)}")
    values = list(reversed(data["values"]))
    opens  = [float(v["open"]) for v in values]
    highs  = [float(v["high"]) for v in values]
    lows   = [float(v["low"]) for v in values]
    closes = [float(v["close"]) for v in values]
    return opens, highs, lows, closes

def fetch_daily_pivot():
    url = (
        f"https://api.twelvedata.com/time_series"
        f"?symbol={urllib.parse.quote(SYMBOL)}"
        f"&interval=1day&outputsize=2&apikey={TWELVE_DATA_API_KEY}"
    )
    data = http_get_json(url)
    if "values" not in data or len(data["values"]) < 2:
        raise RuntimeError(f"Daily fetch error: {data.get('message', data)}")
    prev = data["values"][1]
    dH, dL, dC = float(prev["high"]), float(prev["low"]), float(prev["close"])
    p  = (dH + dL + dC) / 3.0
    r1 = (2.0 * p) - dL
    s1 = (2.0 * p) - dH
    r2 = p + (dH - dL)
    s2 = p - (dH - dL)
    return {"P": p, "R1": r1, "S1": s1, "R2": r2, "S2": s2}

# ==================== PURE PYTHON INDICATORS ====================
def calc_ema_series(values, period):
    k = 2.0 / (period + 1)
    ema = [values[0]]
    for v in values[1:]:
        ema.append(v * k + ema[-1] * (1.0 - k))
    return ema

def calc_wilder_smooth(values, period):
    alpha = 1.0 / period
    out = [values[0]]
    for v in values[1:]:
        out.append(out[-1] * (1.0 - alpha) + v * alpha)
    return out

def analyze_timeframe(highs, lows, closes, flat_threshold=1.5, bb_sideways=6.0):
    ema20 = calc_ema_series(closes, 20)[-1]
    ema50 = calc_ema_series(closes, 50)[-1]

    # RSI (14)
    gains, losses = [0.0], [0.0]
    for i in range(1, len(closes)):
        diff = closes[i] - closes[i - 1]
        gains.append(diff if diff > 0 else 0.0)
        losses.append(-diff if diff < 0 else 0.0)
    avg_g = calc_wilder_smooth(gains, 14)
    avg_l = calc_wilder_smooth(losses, 14)
    rsi_series = [100.0 - (100.0 / (1.0 + (g / (l + 1e-9)))) for g, l in zip(avg_g, avg_l)]

    # Bollinger Bands (20, 2.0)
    bb_slice = closes[-20:]
    bb_mean  = sum(bb_slice) / len(bb_slice)
    bb_std   = math.sqrt(sum((x - bb_mean) ** 2 for x in bb_slice) / len(bb_slice))
    bb_width = 4.0 * bb_std

    # ADX, +DI, -DI (14)
    tr_list, pdm_list, mdm_list = [highs[0] - lows[0]], [0.0], [0.0]
    for i in range(1, len(closes)):
        tr = max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1]))
        up   = highs[i] - highs[i - 1]
        down = lows[i - 1] - lows[i]
        pdm  = up if (up > down and up > 0) else 0.0
        mdm  = down if (down > up and down > 0) else 0.0
        tr_list.append(tr)
        pdm_list.append(pdm)
        mdm_list.append(mdm)

    tr_s  = calc_wilder_smooth(tr_list, 14)
    pdm_s = calc_wilder_smooth(pdm_list, 14)
    mdm_s = calc_wilder_smooth(mdm_list, 14)

    pdi_list = [100.0 * p / (t + 1e-9) for p, t in zip(pdm_s, tr_s)]
    mdi_list = [100.0 * m / (t + 1e-9) for m, t in zip(mdm_s, tr_s)]
    dx_list  = [100.0 * abs(p - m) / (p + m + 1e-9) for p, m in zip(pdi_list, mdi_list)]
    adx_list = calc_wilder_smooth(dx_list, 14)

    price    = closes[-1]
    adx      = adx_list[-1]
    prev_adx = adx_list[-2]
    pdi      = pdi_list[-1]
    mdi      = mdi_list[-1]
    rsi      = rsi_series[-1]

    if adx < 20.0 or bb_width < bb_sideways:
        regime = "SIDEWAYS"
    elif adx >= 22.0 and price > ema20 and ema20 > ema50 and pdi > mdi:
        regime = "UPTREND"
    elif adx >= 22.0 and price < ema20 and ema20 < ema50 and mdi > pdi:
        regime = "DOWNTREND"
    else:
        regime = "MIXED"

    if abs(ema20 - ema50) < flat_threshold:
        ema_txt = "ফ্ল্যাট / জড়ানো"
    elif ema20 > ema50:
        ema_txt = "বুলিশ (20 ওপরে)"
    else:
        ema_txt = "বিয়ারিশ (20 নিচে)"

    return {
        "price": price,
        "prev_close": closes[-2],
        "ema20": ema20,
        "ema50": ema50,
        "ema_txt": ema_txt,
        "rsi": rsi,
        "bb_width": bb_width,
        "adx": adx,
        "prev_adx": prev_adx,
        "pdi": pdi,
        "mdi": mdi,
        "regime": regime,
        "swing_h": max(highs[-20:]),
        "swing_l": min(lows[-20:]),
        "prev_swing_h": max(highs[-21:-1]),
        "prev_swing_l": min(lows[-21:-1])
    }

def regime_badge(r):
    return {
        "SIDEWAYS":  "🦀 SIDEWAYS",
        "UPTREND":   "🚀 STRONG UPTREND",
        "DOWNTREND": "🩸 STRONG DOWNTREND",
        "MIXED":     "⚖️ MIXED / TRANSITION"
    }[r]

def rsi_label(r):
    if r >= 70: return "ওভারবট"
    if r <= 30: return "ওভারসোল্ড"
    if r >= 55: return "বুলিশ"
    if r <= 45: return "বিয়ারিশ"
    return "নিরপেক্ষ"

# ==================== MAIN ====================
def main():
    _, h15, l15, c15 = fetch_candles("15min", 100)
    _, h5,  l5,  c5  = fetch_candles("5min", 100)
    piv = fetch_daily_pivot()

    m15 = analyze_timeframe(h15, l15, c15, flat_threshold=1.5, bb_sideways=6.0)
    m5  = analyze_timeframe(h5,  l5,  c5,  flat_threshold=0.8, bb_sideways=3.5)

    price = m5["price"]

    res_candidates = [x for x in [m15["swing_h"], piv["R1"], piv["R2"]] if x > price]
    sup_candidates = [x for x in [m15["swing_l"], piv["S1"], piv["S2"]] if x < price]
    next_r = min(res_candidates) if res_candidates else max(m15["swing_h"], piv["R2"])
    next_s = max(sup_candidates) if sup_candidates else min(m15["swing_l"], piv["S2"])

    alerts = []
    if (price >= m15["prev_swing_h"] + BREAKOUT_BUFFER and m15["prev_close"] < m15["prev_swing_h"] + BREAKOUT_BUFFER) or \
       (price >= piv["R1"] + BREAKOUT_BUFFER and m15["prev_close"] < piv["R1"] + BREAKOUT_BUFFER):
        alerts.append("🚨 <b>BULLISH BREAKOUT!</b> রেজিস্ট্যান্স ভেঙে প্রাইস ওপরে!")
    elif (price <= m15["prev_swing_l"] - BREAKOUT_BUFFER and m15["prev_close"] > m15["prev_swing_l"] - BREAKOUT_BUFFER) or \
         (price <= piv["S1"] - BREAKOUT_BUFFER and m15["prev_close"] > piv["S1"] - BREAKOUT_BUFFER):
        alerts.append("🚨 <b>BEARISH BREAKDOWN!</b> সাপোর্ট ভেঙে প্রাইস নিচে!")

    if m15["regime"] in ("UPTREND", "DOWNTREND") and m15["prev_adx"] >= 30.0 and (m15["adx"] < m15["prev_adx"] - 0.5):
        alerts.append(f"⚠️ <b>EARLY WARNING (M15):</b> ট্রেন্ড দুর্বল হচ্ছে (ADX {m15['prev_adx']:.1f} ➔ {m15['adx']:.1f})")

    r15, r5 = m15["regime"], m5["regime"]
    if r15 == "UPTREND" and r5 == "UPTREND":
        verdict = "🚀 <b>ডাবল বুলিশ কনফ্লুয়েন্স:</b> M15 ও M5 দুটোই শক্তিশালী আপট্রেন্ড। Sell DCA বন্ধ রাখুন; শুধু Buy বা পুলব্যাক দেখুন।"
    elif r15 == "UPTREND" and r5 in ("DOWNTREND", "SIDEWAYS", "MIXED"):
        verdict = "🔄 <b>আপট্রেন্ডে পুলব্যাক:</b> মূল ট্রেন্ড (M15) ওপরে, কিন্তু M5 সাময়িক বিশ্রাম/নিচে। সাপোর্টের কাছে Buy-এর সুযোগ খুঁজুন।"
    elif r15 == "DOWNTREND" and r5 == "DOWNTREND":
        verdict = "🩸 <b>ডাবল বিয়ারিশ কনফ্লুয়েন্স:</b> M15 ও M5 দুটোই শক্তিশালী ডাউনট্রেন্ড। Buy DCA বন্ধ রাখুন; শুধু Sell দেখুন।"
    elif r15 == "DOWNTREND" and r5 in ("UPTREND", "SIDEWAYS", "MIXED"):
        verdict = "🔄 <b>ডাউনট্রেন্ডে বাউন্স:</b> মূল ট্রেন্ড (M15) নিচে, M5 সাময়িক ওপরে উঠছে। রেজিস্ট্যান্সের কাছে Sell-এর সুযোগ খুঁজুন।"
    elif r15 == "SIDEWAYS":
        verdict = "🦀 <b>রেঞ্জ মার্কেট:</b> M15 সাইডওয়েজ। সাপোর্ট-রেজিস্ট্যান্সের ভেতর ছোট স্ক্যাল্পিং ও $৫ গ্যাপে DCA-র অনুকূল সময়।"
    else:
        verdict = "⚖️ <b>অস্পষ্ট মার্কেট:</b> ইন্ডিকেটরগুলো একমত নয়। তাড়াহুড়ো না করে ছোট লটে সতর্ক থাকুন।"

    ist_now = (datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)).strftime("%I:%M %p IST")
    alert_block = ("\n".join(alerts) + "\n-----------------------------------------\n") if alerts else ""

    msg = (
        f"📊 <b>GOLD PULSE — M15 + M5</b> ({ist_now})\n"
        f"💰 <b>Price Now:</b> ${price:.2f}\n"
        "-----------------------------------------\n"
        f"{alert_block}"
        f"🧭 <b>M15 (মূল ট্রেন্ড):</b> {regime_badge(r15)}\n"
        f"• ADX: {m15['adx']:.1f} (+DI: {m15['pdi']:.1f} | -DI: {m15['mdi']:.1f})\n"
        f"• EMA 20/50: {m15['ema_txt']} | RSI: {m15['rsi']:.1f} ({rsi_label(m15['rsi'])})\n"
        f"• BB Width: ${m15['bb_width']:.1f}\n\n"
        f"⚡ <b>M5 (দ্রুত মোমেন্টাম):</b> {regime_badge(r5)}\n"
        f"• ADX: {m5['adx']:.1f} (+DI: {m5['pdi']:.1f} | -DI: {m5['mdi']:.1f})\n"
        f"• EMA 20/50: {m5['ema_txt']} | RSI: {m5['rsi']:.1f} ({rsi_label(m5['rsi'])})\n\n"
        f"🎯 <b>Hybrid S/R Zones (M15 + Daily):</b>\n"
        f"• <b>Next Resistance:</b> ${next_r:.2f}\n"
        f"   ↳ Swing H: ${m15['swing_h']:.2f} | R1: ${piv['R1']:.2f} | R2: ${piv['R2']:.2f}\n"
        f"• <b>Next Support:</b> ${next_s:.2f}\n"
        f"   ↳ Swing L: ${m15['swing_l']:.2f} | S1: ${piv['S1']:.2f} | S2: ${piv['S2']:.2f}\n"
        f"• <b>Daily Pivot:</b> ${piv['P']:.2f}\n"
        "-----------------------------------------\n"
        f"💡 {verdict}"
    )

    send_telegram(msg)
    print("Alert sent successfully!")

if __name__ == "__main__":
    main()
