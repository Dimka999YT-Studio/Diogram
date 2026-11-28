"""Виртуальные номера Diogram: +999 XXXX XXXX (8 цифр). SQL: supabase/migrations/20261130_vnumbers.sql.
Номер принадлежит аккаунту и годится для входа (вместо почты, пароль тот же). Продаются за звёзды Telegram в боте @DiogramRobot
из запаса `vnumber_stock`, который пополняет owner (в боте); случайный номер берётся из запаса. Редкость считается по рисунку цифр,
цена в звёздах зависит от неё (константы ниже). Владелец может выдать номер бесплатно; резерв (source=reserve) купить нельзя."""
import hashlib
import re
import secrets
from datetime import datetime, timedelta, timezone

from db import supabase

PREFIX = "+999"
MAX_PER_USER = 3          # номеров на аккаунт / Telegram (резерв не считается)
CODE_MINUTES = 10         # жизнь кода регистрации по номеру
CODE_ATTEMPTS = 5
# Цены по умолчанию в звёздах Telegram (по редкости); owner может назначить свою цену каждому номеру.
STARS = {"common": 100, "rare": 300, "epic": 1000, "legend": 5000}
TIER_NAMES = {"common": "Обычный", "rare": "Редкий", "epic": "Эпический", "legend": "Легендарный"}
_RE = re.compile(r"^[0-9]{8}$")


def fmt(n): return f"{PREFIX} {n[:4]} {n[4:]}"


def normalize(raw):
    """Строка (с +999, пробелами, дефисами) → 8 цифр или None."""
    if not isinstance(raw, str): return None
    d = re.sub(r"\D", "", raw)
    if len(d) == 11 and d.startswith("999"): d = d[3:]
    return d if _RE.match(d) else None


def _longest_run(n):
    best = cur = 1
    for i in range(1, len(n)):
        cur = cur + 1 if n[i] == n[i - 1] else 1
        best = max(best, cur)
    return best


def _has_seq(n, k=4):
    for i in range(len(n) - k + 1):
        s = n[i:i + k]
        if all(int(s[j + 1]) - int(s[j]) == 1 for j in range(k - 1)) or all(int(s[j]) - int(s[j + 1]) == 1 for j in range(k - 1)): return True
    return False


def tier(n):
    """common | rare | epic | legend по рисунку цифр."""
    if len(set(n)) == 1 or n.startswith("0000000"): return "legend"
    if _longest_run(n) >= 5 or n[:4] == n[4:] or n == n[::-1] or n.startswith("000000"): return "epic"
    if _longest_run(n) >= 4 or "999" in n or _has_seq(n, 4) or n.startswith("00000") or n[:2] == n[2:4] == n[4:6] == n[6:]: return "rare"
    return "common"


def stars(n): return STARS[tier(n)]


def _rows(q): return q.execute().data or []


def mine(uid):
    rows = _rows(supabase.table("vnumbers").select("number,is_main,source,price,created_at").eq("user_id", uid).neq("source", "reserve").order("created_at"))
    return [{"number": r["number"], "text": fmt(r["number"]), "is_main": bool(r["is_main"]), "tier": tier(r["number"]), "tier_name": TIER_NAMES[tier(r["number"])], "source": r["source"]} for r in rows]


def main_text(uid):
    try:
        rows = _rows(supabase.table("vnumbers").select("number").eq("user_id", uid).eq("is_main", True).limit(1))
        return fmt(rows[0]["number"]) if rows else None
    except Exception as e:
        print(f"[vnumbers] main {e!r}"); return None


def holder(number):
    rows = _rows(supabase.table("vnumbers").select("user_id,source").eq("number", number).limit(1))
    return rows[0] if rows else None


def user_id_by_number(number):
    """Для входа: id владельца номера (резерв владельца для входа не годится)."""
    h = holder(number)
    return h["user_id"] if h and h["source"] != "reserve" else None


def info(uid):
    return {"numbers": mine(uid), "max": MAX_PER_USER, "prefix": PREFIX}


def _take(uid, number, source, cost):
    r = supabase.rpc("vnumber_take", {"p_user": uid, "p_number": number, "p_source": source, "p_price": cost, "p_max": MAX_PER_USER}).execute().data
    return r[0] if isinstance(r, list) and r else r


def stock_free(number):
    rows = _rows(supabase.table("vnumber_stock").select("number,tier,price_stars").eq("number", number).is_("sold_at", "null").limit(1))
    return rows[0] if rows else None


def price_of(row):
    """Цена в звёздах: назначил owner, иначе по редкости."""
    return int(row["price_stars"]) if row.get("price_stars") else STARS[tier(row["number"])]


def stock_counts():
    rows = _rows(supabase.table("vnumber_stock").select("tier,sold_at").limit(5000))
    out = {t: 0 for t in TIER_NAMES}
    for r in rows:
        if not r.get("sold_at"): out[r["tier"]] = out.get(r["tier"], 0) + 1
    return out


def stock_add(raws):
    """Строки «номер [цена]» → (добавлено, [(строка, причина)]). Без цены берётся цена редкости."""
    added, skipped, seen = 0, [], set()
    for raw in raws[:1000]:
        whole = normalize(str(raw))
        parts = [] if whole else str(raw).replace(":", " ").split()
        n = whole or (normalize(parts[0]) if parts else None)
        if not n: skipped.append((str(raw)[:20], "нужно 8 цифр")); continue
        price = None
        if len(parts) > 1:
            if not parts[1].isdigit() or not 1 <= int(parts[1]) <= 100000: skipped.append((n, "цена: целое от 1 до 100000 ⭐")); continue
            price = int(parts[1])
        if n in seen: skipped.append((n, "повтор")); continue
        seen.add(n)
        if holder(n): skipped.append((n, "уже у кого-то или в резерве")); continue
        if _rows(supabase.table("vnumber_stock").select("number").eq("number", n).limit(1)): skipped.append((n, "уже в запасе")); continue
        supabase.table("vnumber_stock").insert({"number": n, "tier": tier(n), "price_stars": price}).execute(); added += 1
    return added, skipped


def stock_remove(raw):
    n = normalize(raw)
    if not n: return False
    supabase.table("vnumber_stock").delete().eq("number", n).is_("sold_at", "null").execute()
    return True


def stock_list(limit=60):
    rows = _rows(supabase.table("vnumber_stock").select("number,tier,price_stars").is_("sold_at", "null").order("created_at", desc=True).limit(limit))
    return [{"number": r["number"], "text": fmt(r["number"]), "tier": r["tier"], "stars": price_of(r)} for r in rows]


def quote(raw):
    """Что можно купить (только конкретный номер из запаса). Возвращает (данные | None, ошибка)."""
    n = normalize(raw) if raw else None
    if not n: return None, "Номер: 8 цифр после +999"
    row = stock_free(n)
    if not row: return None, "Этого номера нет в продаже"
    t = tier(n)
    return {"number": n, "text": fmt(n), "tier": t, "tier_name": TIER_NAMES[t], "stars": price_of(row)}, None


def sell(tg, raw, paid_stars, charge_id):
    """После оплаты звёздами: номер получает Telegram-аккаунт (tg_id). Возвращает (статус, номер): ok | dup | limit | empty."""
    n = normalize(raw) if raw else None
    if not n: return "empty", None
    r = supabase.rpc("vnumber_sell", {"p_tg": tg, "p_number": n, "p_stars": int(paid_stars), "p_charge": charge_id, "p_max": MAX_PER_USER}).execute().data
    r = r[0] if isinstance(r, list) and r else (r or {})
    return r.get("status", "empty"), r.get("number")


def owned_by_tg(tg):
    """Купленные в боте активы: номер и статус аккаунта (free = аккаунт не создан, active, banned)."""
    rows = _rows(supabase.table("vnumbers").select("number,user_id,created_at").eq("tg_id", tg).order("created_at"))
    ids = [r["user_id"] for r in rows if r["user_id"]]
    users = {}
    if ids:
        for u in _rows(supabase.table("users").select("id,username,banned").in_("id", ids)): users[u["id"]] = u
    out = []
    for r in rows:
        u = users.get(r["user_id"]) if r["user_id"] else None
        st = "free" if not r["user_id"] else ("banned" if u and u.get("banned") else "active")
        out.append({"number": r["number"], "text": fmt(r["number"]), "tier": tier(r["number"]), "tier_name": TIER_NAMES[tier(r["number"])],
                    "status": st, "username": (u or {}).get("username")})
    return out


def _hash(code): return hashlib.sha256(code.strip().upper().encode("utf-8")).hexdigest()


def make_code(tg, raw):
    """Код регистрации по номеру: показывается в боте, вводится на сайте. Только для своего номера без аккаунта."""
    n = normalize(raw)
    if not n: return None, "Номер: 8 цифр"
    rows = _rows(supabase.table("vnumbers").select("user_id,tg_id,source").eq("number", n).limit(1))
    if not rows or rows[0]["tg_id"] != tg or rows[0]["source"] != "buy": return None, "Это не твой номер"
    if rows[0]["user_id"]: return None, "Аккаунт на этот номер уже создан"
    code = "N%05d" % secrets.randbelow(100000)
    supabase.table("vnumber_codes").upsert({"number": n, "code_hash": _hash(code), "attempts": 0,
        "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=CODE_MINUTES)).isoformat()}).execute()
    return code, None


def use_code(n, code):
    """ok | none | expired | locked | bad (код гасится при успехе)."""
    r = supabase.rpc("vnumber_code_use", {"p_number": n, "p_hash": _hash(code), "p_max_attempts": CODE_ATTEMPTS}).execute().data
    return r[0] if isinstance(r, list) and r else r


def bind(n, uid):
    r = supabase.rpc("vnumber_bind", {"p_number": n, "p_user": uid}).execute().data
    return bool(r)


def give_tg(tg, raw):
    """Выдача номера владельцем напрямую Telegram-аккаунту (в активы, без оплаты). Возвращает (номер | None, ошибка)."""
    n = normalize(raw)
    if not n: return None, "Номер: 8 цифр"
    if len(owned_by_tg(tg)) >= MAX_PER_USER: return None, f"У человека уже {MAX_PER_USER} номера"
    if holder(n): return None, "Номер занят или в резерве"
    try: supabase.table("vnumbers").insert({"number": n, "user_id": None, "tg_id": tg, "is_main": False, "source": "buy", "price": 0}).execute()
    except Exception as e:
        print(f"[vnumbers give_tg] {e!r}"); return None, "Не удалось выдать (номер уже занят?)"
    try: supabase.table("vnumber_stock").delete().eq("number", n).is_("sold_at", "null").execute()
    except Exception as e: print(f"[vnumbers give_tg stock] {e!r}")
    return n, None


def signup_email(n): return f"n{n}@number.diogram.invalid"


def set_main(uid, raw):
    number = normalize(raw)
    if not number: return False, "Номер: 8 цифр"
    h = holder(number)
    if not h or h["user_id"] != uid or h["source"] == "reserve": return False, "Это не твой номер"
    supabase.table("vnumbers").update({"is_main": False}).eq("user_id", uid).eq("is_main", True).execute()
    supabase.table("vnumbers").update({"is_main": True}).eq("number", number).eq("user_id", uid).execute()
    return True, None


def give(uid, raw):
    """Выдача владельцем бесплатно. raw пусто → случайный обычный из запаса. Возвращает (номер | None, ошибка)."""
    if raw:
        number = normalize(raw)
        if not number: return None, "Номер: 8 цифр"
    else:
        rows = _rows(supabase.table("vnumber_stock").select("number").eq("tier", "common").is_("sold_at", "null").limit(200))
        if not rows: return None, "В запасе нет обычных номеров"
        number = secrets.choice(rows)["number"]
    res = _take(uid, number, "gift", 0)
    if res == "taken": return None, "Номер занят"
    if res != "ok": return None, f"У человека уже {MAX_PER_USER} номера"
    try: supabase.table("vnumber_stock").update({"sold_at": datetime.now(timezone.utc).isoformat(), "sold_to": uid}).eq("number", number).is_("sold_at", "null").execute()
    except Exception as e: print(f"[vnumbers] stock mark {e!r}")
    return number, None


def reserve(raw):
    """Резерв владельца: номер нельзя купить. Возвращает (ok, ошибка)."""
    number = normalize(raw)
    if not number: return False, "Номер: 8 цифр"
    res = _take(1, number, "reserve", 0)
    return (res == "ok"), (None if res == "ok" else "Номер занят")


def release(raw):
    number = normalize(raw)
    if not number: return False
    supabase.table("vnumbers").delete().eq("number", number).execute()
    return True


def admin_list(limit=200):
    rows = _rows(supabase.table("vnumbers").select("number,user_id,source,price,created_at,is_main").order("created_at", desc=True).limit(limit))
    return [{**r, "text": fmt(r["number"]), "tier": tier(r["number"])} for r in rows]
