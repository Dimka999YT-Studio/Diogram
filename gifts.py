"""Подарки (миграция supabase/migrations/20261215_gifts.sql). Подарки: «Сердечко» 30 Di, «Гирлянда» 100 Di (лимитированная, тираж 100, номер выдачи series_no; миграция 20261216_gift_limited.sql).
Покупает отправитель (Di списываются атомарно), подарок уходит в личный чат сообщением типа gift
(file_type = ключ подарка, чтобы клиент нарисовал нужную картинку) и ложится в коллекцию получателя (user_gifts).
Порядок: списать Di -> сообщение -> строка коллекции; при сбое на любом шаге всё откатывается (Di возвращаются, сообщение удаляется)."""
from db import supabase, save_message, spend_balance, add_balance, get_user_by_id

GIFTS = {
    "heart": {"name": "Сердечко", "emoji": "❤️", "price": 30},
    "garland": {"name": "Гирлянда", "emoji": "✨", "price": 100, "limit": 100},
}
LIST_MAX = 200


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
        row = {"key": k, "name": g["name"], "emoji": g["emoji"], "price": g["price"]}
        if g.get("limit"):
            n = issued(k); row["limit"] = g["limit"]; row["left"] = None if n is None else max(0, g["limit"] - n)
        out.append(row)
    return out


def send(sender, recipient_id, chat_id, key):
    """Возвращает (результат, ошибка). Все проверки доступа (чат, приватность, бан) делает вызывающий."""
    g = GIFTS.get(key)
    if not g: return None, "Такого подарка нет"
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
    out = []
    for r in rows:
        g = GIFTS.get(r["gift_key"])
        if not g: continue
        out.append({"id": r["id"], "key": r["gift_key"], "name": g["name"], "emoji": g["emoji"], "hidden": bool(r["hidden"]),
                    "created_at": r["created_at"], "sender": senders.get(r["sender_id"]),
                    "series_no": r.get("series_no"), "limit": g.get("limit")})
    return out


def set_hidden(gift_id, owner_id, hidden):
    r = supabase.table("user_gifts").update({"hidden": bool(hidden)}).eq("id", gift_id).eq("recipient_id", owner_id).execute().data
    return bool(r)
