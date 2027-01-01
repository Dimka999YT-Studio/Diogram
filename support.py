"""Чат с поддержкой (@Support, id 1000030) у каждого нового пользователя. Существующим чаты созданы прямо в базе 1.01.2027."""
import os
from db import supabase, save_message

SUPPORT_ID = int(os.environ.get("SUPPORT_USER_ID") or 1000030)
WELCOME = "👋 Привет! Это поддержка Diogram. Пиши сюда, если что-то не работает, есть вопрос или идея: мы ответим."


def ensure_chat(user_id):
    """Создаёт личный чат пользователя с поддержкой и первое сообщение. Любой сбой только в лог: регистрацию не ломаем."""
    try:
        if not user_id or user_id == SUPPORT_ID: return
        a, b = sorted([user_id, SUPPORT_ID])
        if supabase.table("chats").select("id").eq("user1_id", a).eq("user2_id", b).limit(1).execute().data: return
        if not supabase.table("users").select("id").eq("id", SUPPORT_ID).limit(1).execute().data: return
        chat = (supabase.table("chats").insert({"user1_id": a, "user2_id": b}).execute().data or [None])[0]
        if chat: save_message(chat["id"], SUPPORT_ID, WELCOME, "text")
    except Exception as e:
        print(f"[support] ensure_chat {e!r}")
