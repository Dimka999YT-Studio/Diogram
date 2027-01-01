"""Подарки (миграция supabase/migrations/20261215_gifts.sql). Подарки: «Сердечко» 30 Di, «Гирлянда» 100 Di (лимитированная, тираж 100, номер выдачи series_no; миграция 20261216_gift_limited.sql),
«Цветок лотоса» 99 Di (тираж 250, в магазине с 1.01.2027 20:00 МСК, до этого сервер его не отдаёт и не продаёт; миграция 20261218_lotus_nft_per_gift.sql).
Покупает отправитель (Di списываются атомарно), подарок уходит в личный чат сообщением типа gift
(file_type = ключ подарка, чтобы клиент нарисовал нужную картинку) и ложится в коллекцию получателя (user_gifts).
Порядок: списать Di -> сообщение -> строка коллекции; при сбое на любом шаге всё откатывается (Di возвращаются, сообщение удаляется)."""
import os, secrets
from datetime import datetime, timezone, timedelta
from db import supabase, save_message, spend_balance, add_balance, get_user_by_id

MSK = timezone(timedelta(hours=3))
GIFTS = {
    "heart": {"name": "Сердечко", "emoji": "❤️", "price": 30},
    "garland": {"name": "Гирлянда", "emoji": "✨", "price": 100, "limit": 100},
    # «Цветок лотоса»: до open_at (переменная LOTUS_OPEN_AT, ISO) подарка для клиентов нет: ни в каталоге, ни в продаже
    "square": {"name": "Квадрат", "emoji": "⬜", "price": 50, "limit": 1000},
    "lotus": {"name": "Цветок лотоса", "emoji": "🌸", "price": 99, "limit": 250,
              "open_env": "LOTUS_OPEN_AT", "open_default": datetime(2027, 1, 1, 20, 0, tzinfo=MSK)},
}
LIST_MAX = 200

# NFT (миграции 20261217_gift_nft.sql и 20261218_lotus_nft_per_gift.sql): с даты open_default владелец может превратить свой подарок в NFT за Di
# (цена зависит от номера подарка в тираже: tiers = (последний номер диапазона, цена)). Модель (1..models), фон и узор выпадают случайно,
# номер NFT выдаёт SQL-функция отдельно для каждого подарка (#1.. у гирлянды и #1.. у лотоса). До даты сервер вообще не отдаёт NFT-поля и цены.
# Для проверки дату можно сдвинуть переменной (ISO, например 2026-12-31T23:53:00+03:00): NFT_OPEN_AT у гирлянды, NFT_OPEN_AT_LOTUS у лотоса.
NFT = {
    "garland": {"models": 25, "env": "NFT_OPEN_AT", "open_default": datetime(2026, 12, 31, 23, 53, tzinfo=MSK),
                "tiers": ((10, 599), (50, 100), (100, 25))},
    "lotus": {"models": 30, "env": "NFT_OPEN_AT_LOTUS", "open_default": datetime(2027, 2, 28, 23, 50, tzinfo=MSK),
              "tiers": ((10, 1005), (50, 501), (100, 499), (202, 250), (250, 101))},
}
# «Квадрат»: NFT открывается не по дате, а когда выдано `open_after` подарков (10 из 1000); 40 моделей; цена по номеру: №1-10 9999, №11-42 5000, №43-99 1000, №100-1000 952.
# Цена квадрата зависит не от номера подарка, а от порядка превращения (by_order): первые 10 превращений по 9999 Di, 11-42 по 5000, 43-99 по 1000, 100-1000 по 952.
NFT["square"] = {"models": 40, "env": None, "open_default": None, "open_after": 10, "by_order": True,
                 "tiers": ((10, 9999), (42, 5000), (99, 1000), (1000, 952))}
NFT_BGS, NFT_PATTERNS = 8, 8
NFT_NOT_YET = "Пока недоступно"
# оставлено для старых имён
NFT_MODELS = NFT["garland"]["models"]; NFT_KEY = "garland"; NFT_OPEN_DEFAULT = NFT["garland"]["open_default"]


def _env_date(name, default):
    raw = (os.environ.get(name) or "").strip() if name else ""
    if raw:
        try:
            d = datetime.fromisoformat(raw)
            return d if d.tzinfo else d.replace(tzinfo=MSK)
        except Exception: pass
    return default


def gift_open_at(key):
    g = GIFTS.get(key) or {}
    return _env_date(g.get("open_env"), g.get("open_default")) if g.get("open_default") else None


def gift_is_open(key):
    """Подарок есть в продаже (у «Сердечка» и «Гирлянды» даты нет, они открыты всегда)."""
    d = gift_open_at(key)
    return d is None or datetime.now(timezone.utc) >= d


def nft_open_at(key="garland"):
    c = NFT[key]; return _env_date(c["env"], c["open_default"]) if c.get("open_default") else None


_open_cache = {}


def nft_is_open(key="garland"):
    """NFT доступен: по дате (гирлянда, лотос) или после выдачи open_after подарков (квадрат; считаем не чаще раза в 15 с, открывшись, остаётся открытым)."""
    c = NFT.get(key)
    if not c: return False
    if c.get("open_after"):
        import time
        hit = _open_cache.get(key)
        if hit and (hit[0] or time.time() - hit[1] < 15): return hit[0]
        n = issued(key); ok = n is not None and n >= c["open_after"]
        _open_cache[key] = (ok, time.time()); return ok
    return datetime.now(timezone.utc) >= nft_open_at(key)


def nft_price(series_no, key="garland"):
    """Цена превращения по номеру подарка в тираже (гирлянда: №1-10 = 599 Di, №11-50 = 100, №51-100 = 25;
    лотос: №1-10 = 1005, №11-50 = 501, №51-100 = 499, №101-202 = 250, №203-250 = 101)."""
    c = NFT.get(key)
    if not c or not series_no or series_no < 1: return None
    for last, price in c["tiers"]:
        if series_no <= last: return price
    return None


def nft_count(key):
    """Сколько NFT этого подарка уже сделано; None, если не прочиталось."""
    try:
        r = supabase.table("user_gifts").select("id", count="exact").eq("gift_key", key).not_.is_("nft_no", "null").limit(1).execute()
        return int(r.count or 0)
    except Exception as e:
        print(f"[gifts] nft_count {e!r}"); return None


def next_nft_price(key, series_no, count=None):
    """Цена превращения сейчас: у гирлянды и лотоса по номеру подарка, у квадрата по порядку превращения (count + 1)."""
    c = NFT.get(key)
    if not c: return None
    if c.get("by_order"):
        n = count if count is not None else nft_count(key)
        return None if n is None else nft_price(n + 1, key)
    return nft_price(series_no, key)


def _nft_view(r):
    if r.get("nft_no") is None: return None
    return {"key": r.get("gift_key"), "no": r["nft_no"], "model": r.get("nft_model"), "bg": r.get("nft_bg"), "pattern": r.get("nft_pattern"), "at": r.get("nft_at")}


import threading
_nft_locks = {}


def make_nft(user, gift_id, expect_price=None, payer=None, markup=0):
    """Один процесс с потоками: превращения одного подарка идут по очереди, чтобы цена (по порядку) совпала с выданным номером."""
    r = supabase.table("user_gifts").select("gift_key").eq("id", gift_id).limit(1).execute().data
    key = r[0]["gift_key"] if r else None
    with _nft_locks.setdefault(key, threading.Lock()):
        return _make_nft(user, gift_id, expect_price, payer, markup)


def _make_nft(user, gift_id, expect_price=None, payer=None, markup=0):
    """Превращает подарок пользователя (гирлянду, лотос или квадрат) в NFT. payer: кто платит (Exchange: другой человек), markup: процент сверху (идёт вызывающему, здесь только списывается). Возвращает (строка подарка, ошибка). Di списываются до, при любом сбое возвращаются.
    Ошибка NFT_NOT_YET значит, что NFT этого подарка ещё не открыт (дата не наступила или выдано мало подарков)."""
    rows = supabase.table("user_gifts").select("*").eq("id", gift_id).eq("recipient_id", user["id"]).limit(1).execute().data
    r = rows[0] if rows else None
    if not r or r["gift_key"] not in NFT: return None, "Подарок не найден"
    key = r["gift_key"]
    if not nft_is_open(key): return None, NFT_NOT_YET
    if r.get("nft_no") is not None: return None, "Уже превращено"
    price = next_nft_price(key, r.get("series_no"))
    if not price: return None, "Этот подарок нельзя превратить"
    if expect_price is not None and int(expect_price) != price: return None, f"Цена изменилась: теперь {price} Di. Обнови страницу."
    name = GIFTS[key]["name"]
    payer_id = (payer or user)["id"]
    total = price + (-(-price * int(markup) // 100) if markup else 0)
    ok, err = spend_balance(payer_id, total, f"Превращение в NFT: «{name}» №{r.get('series_no')}" + (f" (для ID {user['id']})" if payer_id != user["id"] else ""))
    if not ok: return None, err or "Недостаточно Di"
    try:
        res = supabase.rpc("gift_make_nft", {"p_gift": gift_id, "p_owner": user["id"], "p_model": 1 + secrets.randbelow(NFT[key]["models"]),
                                             "p_bg": secrets.randbelow(NFT_BGS), "p_pattern": secrets.randbelow(NFT_PATTERNS)}).execute().data
        if isinstance(res, list): res = res[0] if res else None
        if not res or res.get("error"): raise RuntimeError(f"отказ функции: {res!r}")
        return res, None
    except Exception as e:
        print(f"[gifts] make_nft {e!r}")
        if not add_balance(payer_id, total, "Возврат: превращение не удалось"): print(f"[gifts] !!! возврат Di не прошёл: user={payer_id} price={total}")
        return None, "Не удалось превратить. Di возвращены."


def issued(key):
    """Сколько номеров тиража уже выдано (максимальный series_no); None, если не прочиталось (нет миграции, сбой базы)."""
    try:
        r = supabase.table("user_gifts").select("series_no").eq("gift_key", key).order("series_no", desc=True).limit(1).execute().data
        return int((r[0].get("series_no") if r else 0) or 0)
    except Exception as e:
        print(f"[gifts] issued {e!r}"); return None


def catalog():
    out = []
    for k, g in GIFTS.items():
        if not gift_is_open(k): continue   # до даты подарка для клиентов нет
        row = {"key": k, "name": g["name"], "emoji": g["emoji"], "price": g["price"]}
        if g.get("limit"):
            n = issued(k); row["limit"] = g["limit"]; row["left"] = None if n is None else max(0, g["limit"] - n)
        out.append(row)
    return out


def send(sender, recipient_id, chat_id, key):
    """Возвращает (результат, ошибка). Все проверки доступа (чат, приватность, бан) делает вызывающий."""
    g = GIFTS.get(key)
    if not g or not gift_is_open(key): return None, "Такого подарка нет"
    price = int(g["price"]); limit = g.get("limit")
    if limit:   # быстрая проверка до списания Di; окончательно номер выдаёт SQL-функция под блокировкой
        n = issued(key)
        if n is None: return None, "Этот подарок сейчас недоступен"
        if n >= limit: return None, f"Подарки «{g['name']}» закончились"
    ok, err = spend_balance(sender["id"], price, f"Подарок «{g['name']}» → ID {recipient_id}")
    if not ok: return None, err or "Недостаточно Di"
    msg = None; sold_out = False
    try:
        msg = save_message(chat_id, sender["id"], f"{g['emoji']} Подарок «{g['name']}»", "gift", file_type=key)
        if limit:
            res = supabase.rpc("gift_insert_limited", {"p_key": key, "p_sender": sender["id"], "p_recipient": recipient_id,
                                                      "p_message": (msg or {}).get("id"), "p_price": price, "p_limit": limit}).execute().data
            if isinstance(res, list): res = res[0] if res else None
            if not res: raise RuntimeError("пустой ответ функции")
            if res.get("sold_out"): sold_out = True; raise RuntimeError("тираж закончился")
            return {"message": msg, "gift": res}, None
        row = supabase.table("user_gifts").insert({"gift_key": key, "sender_id": sender["id"], "recipient_id": recipient_id,
                                                  "message_id": (msg or {}).get("id"), "price": price}).execute().data
        if not row: raise RuntimeError("пустой ответ вставки")
        return {"message": msg, "gift": row[0]}, None
    except Exception as e:
        print(f"[gifts] send {e!r}")
        if msg and msg.get("id"):
            try: supabase.table("messages").delete().eq("id", msg["id"]).execute()
            except Exception as e2: print(f"[gifts] не удалось убрать сообщение {e2!r}")
        if not add_balance(sender["id"], price, "Возврат: подарок не отправился"): print(f"[gifts] !!! возврат Di не прошёл: user={sender['id']} price={price}")
        if sold_out: return None, f"Подарки «{g['name']}» закончились. Di возвращены."
        return None, "Не удалось отправить подарок. Di возвращены."


def of_user(owner_id, viewer_id):
    """Коллекция полученных подарков. Чужие скрытые подарки не показываем."""
    q = supabase.table("user_gifts").select("*").eq("recipient_id", owner_id)
    if owner_id != viewer_id: q = q.eq("hidden", False)
    rows = q.order("id", desc=True).limit(LIST_MAX).execute().data or []
    senders = {}
    for sid in {r["sender_id"] for r in rows}:
        u = get_user_by_id(sid)
        if u: senders[sid] = {"id": u["id"], "first_name": u.get("first_name"), "username": u.get("username")}
    out = []; counts = {}
    for r in rows:
        g = GIFTS.get(r["gift_key"])
        if not g: continue
        out.append({"id": r["id"], "key": r["gift_key"], "name": g["name"], "emoji": g["emoji"], "hidden": bool(r["hidden"]),
                    "created_at": r["created_at"], "sender": senders.get(r["sender_id"]),
                    "series_no": r.get("series_no"), "limit": g.get("limit")})
        if nft_is_open(r["gift_key"]):
            nv = _nft_view(r)
            if nv: out[-1]["nft"] = nv
            elif owner_id == viewer_id:
                k = r["gift_key"]
                if k not in counts: counts[k] = nft_count(k) if NFT[k].get("by_order") else None
                p = next_nft_price(k, r.get("series_no"), counts[k])
                if p: out[-1]["nft_price"] = p
    return out


def set_hidden(gift_id, owner_id, hidden):
    r = supabase.table("user_gifts").update({"hidden": bool(hidden)}).eq("id", gift_id).eq("recipient_id", owner_id).execute().data
    return bool(r)


# Новогодний розыгрыш 2027: строки user_gifts с price = 0, выданные 1 января (без отдельной таблицы и миграции)
NY_FROM = "2026-12-31T21:00:00+00:00"   # 1.01.2027 00:00 МСК
NY_TO = "2027-01-03T00:00:00+00:00"


def ny_gift(user_id):
    """Подарок розыгрыша, выпавший игроку, или None."""
    rows = (supabase.table("user_gifts").select("*").eq("recipient_id", user_id).eq("price", 0)
            .gte("created_at", NY_FROM).lt("created_at", NY_TO).order("id").limit(1).execute().data or [])
    if not rows: return None
    r = rows[0]; g = GIFTS.get(r["gift_key"])
    if not g: return None
    u = get_user_by_id(r["sender_id"]) or {}
    return {"key": r["gift_key"], "name": g["name"], "emoji": g["emoji"], "series_no": r.get("series_no"), "limit": g.get("limit"),
            "sender": {"id": u.get("id"), "first_name": u.get("first_name"), "username": u.get("username")}}
