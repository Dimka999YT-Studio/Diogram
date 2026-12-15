"""Подарки (миграция supabase/migrations/20261215_gifts.sql). Сейчас один подарок «Сердечко» за 30 Di.
Покупает отправитель (Di списываются атомарно), подарок уходит в личный чат сообщением типа gift
(file_type = ключ подарка, чтобы клиент нарисовал нужную картинку) и ложится в коллекцию получателя (user_gifts).
Порядок: списать Di -> сообщение -> строка коллекции; при сбое на любом шаге всё откатывается (Di возвращаются, сообщение удаляется)."""
from db import supabase, save_message, spend_balance, add_balance, get_user_by_id

GIFTS = {
    "heart": {"name": "Сердечко", "emoji": "❤️", "price": 30},
}
LIST_MAX = 200


def catalog():
    return [{"key": k, "name": g["name"], "emoji": g["emoji"], "price": g["price"]} for k, g in GIFTS.items()]


def send(sender, recipient_id, chat_id, key):
    """Возвращает (результат, ошибка). Все проверки доступа (чат, приватность, бан) делает вызывающий."""
    g = GIFTS.get(key)
    if not g: return None, "Такого подарка нет"
    price = int(g["price"])
    ok, err = spend_balance(sender["id"], price, f"Подарок «{g['name']}» → ID {recipient_id}")
    if not ok: return None, err or "Недостаточно Di"
    msg = None
    try:
        msg = save_message(chat_id, sender["id"], f"{g['emoji']} Подарок «{g['name']}»", "gift", file_type=key)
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
                    "created_at": r["created_at"], "sender": senders.get(r["sender_id"])})
    return out


def set_hidden(gift_id, owner_id, hidden):
    r = supabase.table("user_gifts").update({"hidden": bool(hidden)}).eq("id", gift_id).eq("recipient_id", owner_id).execute().data
    return bool(r)
