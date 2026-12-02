"""Miner Deal (мини-игра Telegram): состояние игрока и магазин на сервере.
SQL: supabase/migrations/20261205_miner_server.sql. API /api/tgminer/* (Telegram ID из подписанных initData, как в tg_ads).
Баланс TON/BTC и майнеры хранятся здесь (в miner_players по Telegram ID), клиент только показывает и просит действия:
подделать баланс на телефоне нельзя. Просмотр рекламы клиент сообщает сам (серверного подтверждения Adsgram нет),
поэтому награды за рекламу разовые или с таймером, а между «начал смотреть» и «забрал» должно пройти не меньше
MIN_AD_SEC секунд на каждый ролик. Блокировки в памяти процесса (один воркер gunicorn, как и остальные кэши)."""
import secrets
import threading
import time
from datetime import datetime, timezone

from db import supabase
import promo

BASE_POWER_PER_MIN = 0.00000000000001   # базовый майнер, TON в минуту
DEV_PER_DAY = 0.5                       # майнер от @D, TON в сутки
HEART_PER_12H = 0.1                     # майнер Сердце♥, TON за 12 часов
HEART_DAYS = 1                          # живёт сутки
RENT_STEP = 0.1                         # аренда, TON в час
RENT_SEC = 3600
CONTRACT_PAY = 40                       # договор списывает один раз при накоплении
MIN_AD_SEC = 6                          # минимум секунд на один ролик между «начал» и «забрал»
AD_COUNTS = {"ads_btc": 50, "ads_ton": 5, "heart": 4, "rent": 1}
# Подтверждение показов Monetag (postback): включается, когда реклама идёт через Monetag и задан MONETAG_POSTBACK_SECRET.
# Тогда награду за рекламу выдаём, только если Monetag прислал столько показов (monetag_events), сколько роликов в задании.
import os
MONETAG_VERIFY = os.environ.get("AD_NETWORK", "").strip().lower() == "monetag" and bool(os.environ.get("MONETAG_POSTBACK_SECRET", "").strip())
AD_WAIT = "ad_wait"                     # подтверждение ещё не пришло: клиент повторяет запрос
MAX_WINDOW = 365 * 86400                # за один пересчёт не начисляем больше года

DEFAULT = {"ton": 0.0, "btc": 0.0, "hasMiner": False, "contractSigned": False, "contractPaid": False, "devMiner": False,
           "heartMiner": False, "heartMinerEnds": 0.0, "rentActive": False, "rentPower": 0.0, "rentEnds": 0.0, "rentBoosted": False,
           "claimedAdsBtc": False, "claimedAdsTon": False, "claimedDevTon": False, "completedScam": False, "completedFake": False,
           "last": 0.0, "pending": None}
PUBLIC_KEYS = [k for k in DEFAULT if k not in ("last", "pending")]

_locks, _locks_guard = {}, threading.Lock()


def _lock(tg):
    with _locks_guard:
        if len(_locks) > 20000: _locks.clear()
        return _locks.setdefault(tg, threading.Lock())


def _load(tg):
    rows = supabase.table("miner_players").select("state").eq("tg_id", tg).limit(1).execute().data or []
    s = dict(DEFAULT)
    if rows and isinstance(rows[0].get("state"), dict): s.update({k: v for k, v in rows[0]["state"].items() if k in DEFAULT})
    return s


def _save(tg, s):
    supabase.table("miner_players").upsert({"tg_id": tg, "state": s, "updated_at": datetime.now(timezone.utc).isoformat()}, on_conflict="tg_id").execute()


def accrue(s, now):
    """Начислить доход с прошлого пересчёта и применить окончания. Меняет s."""
    t0 = float(s.get("last") or now)
    dt = max(0.0, min(now - t0, MAX_WINDOW))
    if s["hasMiner"]: s["ton"] += BASE_POWER_PER_MIN * dt / 60
    if s["rentActive"]:
        s["ton"] += s["rentPower"] * max(0.0, min(dt, s["rentEnds"] - t0)) / 3600
        if now >= s["rentEnds"]: s["rentActive"] = False
    if s["devMiner"]: s["ton"] += DEV_PER_DAY * dt / 86400
    if s["heartMiner"]:
        s["ton"] += HEART_PER_12H * max(0.0, min(dt, s["heartMinerEnds"] - t0)) / (12 * 3600)
        if now >= s["heartMinerEnds"]: s["heartMiner"] = False
    s["last"] = now
    if s["hasMiner"] and s["contractSigned"] and not s["contractPaid"] and s["ton"] >= CONTRACT_PAY:
        s["ton"] -= CONTRACT_PAY; s["contractPaid"] = True
    return s


def _public(s, now):
    out = {k: s[k] for k in PUBLIC_KEYS}
    out["ton"] = round(float(s["ton"]), 14); out["btc"] = round(float(s["btc"]), 8)
    out["rentPower"] = round(float(s["rentPower"]), 8)
    out["now"] = now
    return out


def shop(tg):
    items = supabase.table("miner_shop_items").select("id,title,descr,price_ton,price_btc,kind,stock,sort").eq("active", True).order("sort").execute().data or []
    bought = {r["item_id"]: r.get("code") for r in (supabase.table("miner_purchases").select("item_id,code").eq("tg_id", tg).execute().data or [])}
    out = []
    for it in items:
        if it["kind"] == "pool":
            left = supabase.table("miner_shop_codes").select("id", count="exact").eq("item_id", it["id"]).is_("taken_by", "null").limit(1).execute().count or 0
        else:
            left = it["stock"] if it["stock"] is not None else 0   # без числа = закончено
        out.append({"id": it["id"], "title": it["title"], "descr": it.get("descr"), "price_ton": float(it["price_ton"]), "price_btc": float(it["price_btc"]),
                    "left": left, "owned": it["id"] in bought, "code": bought.get(it["id"])})
    return out


def get_state(tg):
    with _lock(tg):
        now = time.time()
        s = accrue(_load(tg), now)
        _save(tg, s)
        return {"ok": True, "state": _public(s, now), "shop": shop(tg)}


def _eligible_fake(s): return not s["completedFake"] and (s["hasMiner"] or s["devMiner"] or s["rentActive"] or s["heartMiner"])


def act(tg, action, kind=None):
    """Одно действие игрока. Возвращает {ok, error?, state}. Условия те же, что видит игрок в предложениях биржи."""
    with _lock(tg):
        now = time.time()
        s = accrue(_load(tg), now)
        s["_tg"] = tg
        err = _do(s, action, kind, now)
        s.pop("_tg", None)
        if not err: _save(tg, s)
        else: _save(tg, s)   # пересчёт доходов сохраняем в любом случае
        res = {"ok": not err, "state": _public(s, now)}
        if err: res["error"] = err
        return res


def _claim_ads(s, key, now):
    """Проверка «начал смотреть рекламу» и достаточного времени. Возвращает текст ошибки или None (и сбрасывает ожидание)."""
    p = s.get("pending")
    n = AD_COUNTS[key]
    if not isinstance(p, dict) or p.get("kind") != key: return "Сначала начни просмотр рекламы"
    el = now - float(p.get("t") or 0)
    if el < n * MIN_AD_SEC: return "Реклама не досмотрена"
    if MONETAG_VERIFY:
        try:
            got = supabase.rpc("monetag_consume", {"p_tg": int(s.get("_tg") or 0), "p_since": datetime.fromtimestamp(float(p.get("t") or 0) - 5, timezone.utc).isoformat(), "p_need": n}).execute().data
        except Exception as e:
            print(f"[monetag consume] {e!r}"); return "Сервис недоступен"
        if not got: return AD_WAIT
    s["pending"] = None
    return None


def _do(s, action, kind, now):
    if action == "ads_start":
        if kind not in AD_COUNTS: return "Неизвестное действие"
        s["pending"] = {"kind": kind, "t": now}
        return None
    if action == "sign":
        if s["hasMiner"] or s["contractSigned"]: return "Договор уже подписан"
        s["contractSigned"] = True; s["contractPaid"] = False; s["hasMiner"] = True; return None
    if action == "scam_agree":
        if s["completedScam"]: return "Предложение уже закрыто"
        if s["ton"] < 10: return "Не хватает TON (нужно 10)"
        s["ton"] -= 10; s["completedScam"] = True; return None
    if action == "scam_refuse":
        s["completedScam"] = True; return None
    if action == "dev_miner":
        s["devMiner"] = True; return None
    if action == "dev_ton":
        if s["claimedDevTon"]: return "Уже получено"
        s["ton"] += 0.3; s["claimedDevTon"] = True; return None
    if action == "ads_btc":
        if s["claimedAdsBtc"]: return "Уже получено"
        e = _claim_ads(s, "ads_btc", now)
        if e: return e
        s["btc"] += 1; s["claimedAdsBtc"] = True; return None
    if action == "ads_ton":
        if s["claimedAdsTon"]: return "Уже получено"
        e = _claim_ads(s, "ads_ton", now)
        if e: return e
        s["ton"] += 0.1; s["claimedAdsTon"] = True; return None
    if action == "heart":
        if s["heartMiner"] or s["heartMinerEnds"]: return "Уже получено"
        e = _claim_ads(s, "heart", now)
        if e: return e
        s["heartMiner"] = True; s["heartMinerEnds"] = now + HEART_DAYS * 86400; return None
    if action == "rent":
        if not s["hasMiner"]: return "Сначала подпиши договор на бирже"
        if s["rentActive"]: return "Аренда уже активна"
        # аренда бесплатная: реклама не нужна (правила Adsgram, п. 3); реклама только даёт необязательный бонус ×2 (rent_boost)
        s["rentPower"] = RENT_STEP; s["rentActive"] = True; s["rentBoosted"] = False; s["rentEnds"] = now + RENT_SEC; return None
    if action == "rent_boost":
        if not s["rentActive"]: return "Сначала арендуй майнер"
        if s["rentBoosted"]: return "Бонус уже получен"
        e = _claim_ads(s, "rent", now)
        if e: return e
        s["rentPower"] = RENT_STEP * 2; s["rentBoosted"] = True; return None
    if action == "fake_agree":
        if not _eligible_fake(s): return "Предложение недоступно"
        s.update({"ton": 0.0, "btc": 0.0, "hasMiner": False, "contractSigned": False, "devMiner": False, "heartMiner": False, "rentActive": False, "completedFake": True})
        return None
    if action == "fake_refuse":
        s["completedFake"] = True; return None
    return "Неизвестное действие"


def buy(tg, item_id):
    """Покупка товара: списать игровую валюту, выдать товар, при сбое вернуть. Каждый товар один раз на Telegram-аккаунт."""
    if not isinstance(item_id, str) or not item_id or len(item_id) > 40: return {"ok": False, "error": "Нет такого товара"}
    with _lock(tg):
        now = time.time()
        s = accrue(_load(tg), now)
        it = (supabase.table("miner_shop_items").select("*").eq("id", item_id).eq("active", True).limit(1).execute().data or [None])[0]
        if not it: return {"ok": False, "error": "Нет такого товара", "state": _public(s, now)}
        pt, pb = float(it["price_ton"]), float(it["price_btc"])
        if s["ton"] + 1e-12 < pt or s["btc"] + 1e-12 < pb:
            _save(tg, s)
            return {"ok": False, "error": "Не хватает TON или Bitcoin", "state": _public(s, now)}
        s["ton"] = max(0.0, s["ton"] - pt); s["btc"] = max(0.0, s["btc"] - pb)
        _save(tg, s)   # сначала списываем, при сбое вернём

        def refund(msg):
            s["ton"] += pt; s["btc"] += pb
            try: _save(tg, s)
            except Exception as e: print(f"[miner refund] tg={tg} item={item_id} {e!r}")
            return {"ok": False, "error": msg, "state": _public(s, now)}

        try:
            r = supabase.rpc("miner_shop_buy", {"p_tg": tg, "p_item": item_id}).execute().data
            r = r[0] if isinstance(r, list) and r else (r or {})
        except Exception as e:
            print(f"[miner buy] {e!r}"); return refund("Магазин недоступен, попробуй позже")
        st = r.get("status")
        if st == "owned": return refund("Ты уже купил этот товар")
        if st == "sold_out": return refund("Товар закончился")
        if st != "ok": return refund("Нет такого товара")
        code = r.get("code")
        try:
            if it["kind"] == "promo_rainbow":
                rewards, e = promo.clean_rewards({"rainbow": int(it["amount"] or 1)})
                if e: raise RuntimeError(e)
                code = "Mnr" + secrets.token_hex(5)
                row, e = promo.create_code(1, code, "limited", rewards, max_activations=1, note="магазин Miner Deal")
                if e: raise RuntimeError(e)
                supabase.table("miner_purchases").update({"code": code}).eq("tg_id", tg).eq("item_id", item_id).execute()
            elif it["kind"] == "crystals":
                supabase.table("tgbot_users").upsert({"tg_id": tg}, on_conflict="tg_id", ignore_duplicates=True).execute()
                supabase.rpc("tgbot_add", {"p_tg": tg, "p_amount": int(it["amount"])}).execute()
        except Exception as e:
            print(f"[miner deliver] tg={tg} item={item_id} {e!r}")
            try: supabase.rpc("miner_shop_undo", {"p_tg": tg, "p_item": item_id}).execute()
            except Exception as e2: print(f"[miner undo] tg={tg} item={item_id} {e2!r}")
            return refund("Не удалось выдать товар, валюта возвращена")
        print(f"[miner buy] tg={tg} item={item_id}")
        return {"ok": True, "item": item_id, "code": code, "state": _public(s, now), "shop": shop(tg)}


# ---- админка магазина (owner, через бота) ----
import re
_CODE_RE = re.compile(r"[A-Za-z0-9_\-]{3,40}")
MAX_STOCK = 100000


def admin_items():
    """Все товары (и выключенные) с реальным остатком: для pool это свободные коды."""
    items = supabase.table("miner_shop_items").select("id,title,price_ton,price_btc,kind,stock,active,sort").order("sort").execute().data or []
    out = []
    for it in items:
        if it["kind"] == "pool":
            left = supabase.table("miner_shop_codes").select("id", count="exact").eq("item_id", it["id"]).is_("taken_by", "null").limit(1).execute().count or 0
        else:
            left = it["stock"] if it["stock"] is not None else 0
        sold = supabase.table("miner_purchases").select("id", count="exact").eq("item_id", it["id"]).limit(1).execute().count or 0
        out.append({"id": it["id"], "title": it["title"], "kind": it["kind"], "price_ton": float(it["price_ton"]), "price_btc": float(it["price_btc"]),
                    "left": left, "active": bool(it["active"]), "sold": sold})
    return {"ok": True, "items": out}


def _item(item_id):
    if not isinstance(item_id, str) or not item_id or len(item_id) > 40: return None
    return (supabase.table("miner_shop_items").select("*").eq("id", item_id).limit(1).execute().data or [None])[0]


def admin_stock(item_id, text):
    """«+N» добавляет к остатку, «N» задаёт остаток. Только для товаров без пула кодов."""
    it = _item(item_id)
    if not it: return {"error": "Нет такого товара"}
    if it["kind"] == "pool": return {"error": "У этого товара остаток это свободные коды: добавь коды"}
    t = str(text or "").strip()
    m = re.fullmatch(r"(\+?)(\d{1,6})", t)
    if not m: return {"error": "Напиши число (остаток станет таким) или +число (добавить)"}
    n = int(m.group(2))
    cur = int(it["stock"] or 0)
    new = cur + n if m.group(1) else n
    if new > MAX_STOCK: return {"error": f"Не больше {MAX_STOCK}"}
    supabase.table("miner_shop_items").update({"stock": new}).eq("id", item_id).execute()
    print(f"[miner admin] stock {item_id}: {cur} -> {new}")
    return {"ok": True, "left": new}


def admin_codes(item_id, text):
    """Пополнить пул кодов (по одному в строке). Коды должны существовать как активные промокоды сайта."""
    it = _item(item_id)
    if not it: return {"error": "Нет такого товара"}
    if it["kind"] != "pool": return {"error": "Коды добавляются только в товары с пулом (юзернейм)"}
    lines = [l.strip() for l in str(text or "").replace(",", "\n").splitlines() if l.strip()][:200]
    added, skipped = 0, []
    for code in lines:
        if not _CODE_RE.fullmatch(code): skipped.append({"code": code[:40], "why": "неверный формат"}); continue
        if not (supabase.table("promo_codes").select("id").ilike("code", code).eq("active", True).limit(1).execute().data): skipped.append({"code": code, "why": "нет такого активного промокода"}); continue
        if supabase.table("miner_shop_codes").select("id").ilike("code", code).limit(1).execute().data: skipped.append({"code": code, "why": "уже в магазине"}); continue
        try: supabase.table("miner_shop_codes").insert({"item_id": item_id, "code": code}).execute(); added += 1
        except Exception: skipped.append({"code": code, "why": "не удалось добавить"})
    left = supabase.table("miner_shop_codes").select("id", count="exact").eq("item_id", item_id).is_("taken_by", "null").limit(1).execute().count or 0
    return {"ok": True, "added": added, "skipped": skipped[:20], "left": left}


def admin_toggle(item_id):
    it = _item(item_id)
    if not it: return {"error": "Нет такого товара"}
    new = not it["active"]
    supabase.table("miner_shop_items").update({"active": new}).eq("id", item_id).execute()
    return {"ok": True, "active": new}


def monetag_postback(args):
    """Запрос Monetag о показе (GET). Секрет в адресе проверяет server.py. Сохраняем только показы (impression), по одному на ymid.
    Telegram ID берём из поля telegram_id, а если его нет, из префикса ymid вида <tg>.<случайное>."""
    ymid = str(args.get("ymid") or "")[:80]
    if not ymid or str(args.get("event_type") or "") != "impression": return
    tg = str(args.get("telegram_id") or "")
    if not tg.isdigit(): tg = ymid.split(".", 1)[0]
    if not tg.isdigit() or len(tg) > 15: return
    valued = str(args.get("reward_event_type") or "") == "valued"
    if os.environ.get("MONETAG_REQUIRE_VALUED", "").strip() == "1" and not valued: return
    try: price = float(args.get("estimated_price") or 0)
    except ValueError: price = 0.0
    supabase.table("monetag_events").upsert({"ymid": ymid, "tg_id": int(tg), "valued": valued, "price": price}, on_conflict="ymid", ignore_duplicates=True).execute()
