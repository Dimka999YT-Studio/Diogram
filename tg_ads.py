"""Мини-приложение «Кристаллы за рекламу» (Adsgram) в боте @DiogramRobot.
SQL: supabase/migrations/20261204_tgbot_ads.sql. Страница tgapp/ads.html, API /api/tgads/*.
Подлинность Telegram-пользователя проверяется по initData (HMAC от токена бота, переменная TG_BOT_TOKEN).
Просмотр рекламы клиент сообщает сам (серверного подтверждения Adsgram нет), поэтому защита ограничениями:
пауза между показами, дневной лимит и маленькие награды."""
import hashlib
import hmac
import json
import os
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl

from db import supabase

TG_BOT_TOKEN = os.environ.get("TG_BOT_TOKEN", "").strip()       # токен бота: только для проверки initData; пусто = приложение закрыто
ADSGRAM_BLOCK_ID = os.environ.get("ADSGRAM_BLOCK_ID", "").strip()  # ID рекламного блока Adsgram
AD_NETWORK = os.environ.get("AD_NETWORK", "adsgram").strip().lower()    # adsgram | monetag (для /tgapp/miner)
MONETAG_ZONE = os.environ.get("MONETAG_ZONE", "").strip()              # ID зоны Rewarded Interstitial Monetag (только цифры)
MONETAG_SDK_URL = os.environ.get("MONETAG_SDK_URL", "https://libtl.com/sdk.js").strip()

def ad_config():
    """Что отдать странице Miner Deal: сеть и её идентификаторы (публичные). Неверные значения = реклама не настроена."""
    if AD_NETWORK == "monetag" and MONETAG_ZONE.isdigit() and MONETAG_SDK_URL.startswith("https://"):
        return {"net": "monetag", "zone": MONETAG_ZONE, "sdk": MONETAG_SDK_URL}
    return {"net": "adsgram", "block": ADSGRAM_BLOCK_ID or None}
ADS_REWARDS = [0, 2, 3, 5, 10]   # тысячные кристалла по номеру показа за день; дальше последняя награда
ADS_CAP = 20                     # показов в сутки (по МСК)
ADS_GAP = 25                     # секунд между засчитанными показами
INIT_MAX_AGE = 24 * 3600         # initData старше суток не принимаем
MSK = timezone(timedelta(hours=3))


def verify_init_data(init_data):
    """Telegram ID из подписанных initData или None."""
    if not TG_BOT_TOKEN or not isinstance(init_data, str) or not init_data or len(init_data) > 4096: return None
    try: pairs = dict(parse_qsl(init_data, keep_blank_values=True, strict_parsing=True))
    except ValueError: return None
    got = pairs.pop("hash", None)
    if not got: return None
    check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", TG_BOT_TOKEN.encode("utf-8"), hashlib.sha256).digest()
    want = hmac.new(secret, check.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(want, got): return None
    try:
        if time.time() - int(pairs.get("auth_date", "0")) > INIT_MAX_AGE: return None
        uid = json.loads(pairs.get("user", "{}")).get("id")
    except Exception: return None
    return uid if isinstance(uid, int) and not isinstance(uid, bool) and uid > 0 else None


def _today(): return datetime.now(MSK).date()


def state(tg_id):
    rows = supabase.table("tgbot_users").select("crystals,ads_day,ads_today,ads_last").eq("tg_id", tg_id).limit(1).execute().data or []
    u = rows[0] if rows else {}
    shown = int(u.get("ads_today") or 0) if str(u.get("ads_day") or "") == str(_today()) else 0
    return {"crystals": int(u.get("crystals") or 0), "shown": shown, "cap": ADS_CAP, "rewards": ADS_REWARDS, "gap": ADS_GAP,
            "block_id": ADSGRAM_BLOCK_ID or None}


def claim(tg_id):
    r = supabase.rpc("tgbot_ad_claim", {"p_tg": tg_id, "p_today": str(_today()), "p_cap": ADS_CAP, "p_gap": ADS_GAP, "p_rewards": ADS_REWARDS}).execute().data
    r = r[0] if isinstance(r, list) and r else (r or {})
    return {"status": r.get("status", "error"), "reward": int(r.get("reward") or 0), "crystals": int(r.get("crystals") or 0),
            "shown": int(r.get("shown") or 0), "cap": ADS_CAP, "wait": int(r.get("wait_seconds") or 0)}
