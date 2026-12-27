"""Чат на собрании в Diogram Space Station: 10 бесплатных сообщений в сутки (МСК), дальше PRICE Di (миграция 20261228).
Журнал сообщений хранится KEEP_DAYS дней, читает только owner. Без миграции чат работает бесплатно, журнал пуст."""
import threading, time
from datetime import datetime, timedelta, timezone

from db import supabase

FREE_PER_DAY = 10
PRICE = 0.01
KEEP_DAYS = 30
MSK = timezone(timedelta(hours=3))
_last_purge = 0.0
_ok_cache = {"ok": True, "t": 0.0}


def _day():
    return datetime.now(MSK).date().isoformat()


def charge(uid):
    """Списывает за сообщение. Возвращает (ok, info, err): info = {paid, used, free_left, balance, day}.
    Нет миграции или сбой базы: сообщение пропускается бесплатно (чат не блокируется)."""
    day = _day()
    try:
        r = supabase.rpc("space_chat_charge", {"p_user": int(uid), "p_day": day, "p_free": FREE_PER_DAY, "p_price": PRICE}).execute().data
        row = (r[0] if isinstance(r, list) and r else r) or {}
        if not row: raise RuntimeError("пустой ответ")
        if not row.get("ok"):
            return False, {"balance": float(row.get("balance") or 0), "free_left": 0}, "Не хватает Di: сообщение стоит %s Di" % PRICE
        used = int(row.get("used") or 0)
        return True, {"paid": bool(row.get("paid")), "used": used, "free_left": max(0, FREE_PER_DAY - used), "balance": float(row.get("balance") or 0), "day": day}, None
    except Exception as e:
        print(f"[space_chat] списание не удалось, сообщение пропущено: {e!r}")
        return True, None, None


def refund(uid, info):
    if not info: return
    try: supabase.rpc("space_chat_refund", {"p_user": int(uid), "p_day": info["day"], "p_paid": bool(info["paid"]), "p_price": PRICE}).execute()
    except Exception as e: print(f"[space_chat] возврат не удался (uid {uid}): {e!r}")


def info(uid):
    """Сколько бесплатных осталось сегодня."""
    try:
        r = supabase.table("space_chat_daily").select("used").eq("user_id", int(uid)).eq("day", _day()).limit(1).execute().data or []
        used = int(r[0]["used"]) if r else 0
    except Exception:
        used = 0
    return {"free_left": max(0, FREE_PER_DAY - used), "free": FREE_PER_DAY, "price": PRICE}


def _write(rec):
    global _last_purge
    try:
        supabase.table("space_chat_log").insert(rec).execute()
        now = time.time()
        if now - _last_purge > 3600:
            _last_purge = now
            cut = (datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)).isoformat()
            supabase.table("space_chat_log").delete().lt("created_at", cut).execute()
    except Exception as e:
        print(f"[space_chat] журнал не записался: {e!r}")


def save(room, uid, name, role, paid, text):
    rec = {"room": str(room)[:10], "user_id": int(uid), "name": str(name)[:60], "role": str(role or "crew")[:10], "paid": bool(paid), "text": str(text)[:200]}
    threading.Thread(target=_write, args=(rec,), daemon=True).start()


def export_txt(days=1, limit=5000):
    days = max(1, min(int(days), KEEP_DAYS)); limit = max(1, min(int(limit), 20000))
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    rows = supabase.table("space_chat_log").select("*").gte("created_at", since).order("id", desc=True).limit(limit).execute().data or []
    rows.reverse()
    out = [f"Чат Space Station, последние {days} дн., сообщений: {len(rows)}"]
    for r in rows:
        try: t = datetime.fromisoformat(str(r["created_at"]).replace("Z", "+00:00")).astimezone(MSK).strftime("%Y-%m-%d %H:%M:%S")
        except Exception: t = str(r.get("created_at"))
        who = "саботажник" if r.get("role") == "traitor" else "сотрудник"
        text = " ".join(str(r.get("text") or "").split())
        out.append(f"{t} МСК | комната {r.get('room')} | {r.get('name')} (id {r.get('user_id')}, {who}{', платно' if r.get('paid') else ''}): {text}")
    return "\n".join(out) + "\n", len(rows)
