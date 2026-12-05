"""Кастомные эмодзи (как в Telegram). SQL: supabase/migrations/20261207_custom_emoji.sql.
Наборы создаёт owner через бота @DiogramRobot (название, затем картинки). В тексте эмодзи это токен ⟦e:ID⟧; клиент рисует его
картинкой /api/emoji/i/ID. Токены в сообщениях ставит только owner (остальным сервер вырезает: strip_tokens).
Нажатие на эмодзи в чате открывает набор (название и все эмодзи), owner может сохранить набор и выбирать из него при отправке."""
import re
import threading
import time

from db import supabase
from orgs import process_icon, _is_id

TOKEN_RE = re.compile(r"⟦e:(\d{1,12})⟧")
MAX_PACKS = 200
MAX_ITEMS = 120
NAME_MAX = 60
MAX_SAVED = 100
_lock = threading.Lock()
_url_cache = {}      # emoji id -> (url, t)
_status = {"t": 0.0, "map": {}}


def strip_tokens(text):
    return TOKEN_RE.sub("", text) if isinstance(text, str) else text


def plain(text):
    return TOKEN_RE.sub("🙂", text) if isinstance(text, str) else text


def _clean_name(name):
    name = " ".join(str(name or "").split())
    return name[:NAME_MAX] if name else None


def create_pack(name, uid):
    name = _clean_name(name)
    if not name: return None, "Название пустое"
    if (supabase.table("emoji_packs").select("id", count="exact").limit(1).execute().count or 0) >= MAX_PACKS: return None, "Слишком много наборов"
    r = supabase.table("emoji_packs").insert({"name": name, "created_by": uid}).execute().data
    return (r[0] if r else None), (None if r else "Не удалось создать набор")


def add_item(pack_id, raw):
    """Картинка (до 2 МБ, PNG 128 px) в набор. Возвращает (элемент, ошибка)."""
    png, err = process_icon(raw)
    if err: return None, err
    p = supabase.table("emoji_packs").select("id").eq("id", pack_id).limit(1).execute().data
    if not p: return None, "Набор не найден"
    n = supabase.table("emoji_items").select("id", count="exact").eq("pack_id", pack_id).limit(1).execute().count or 0
    if n >= MAX_ITEMS: return None, f"В наборе уже {MAX_ITEMS} эмодзи"
    path = f"emoji/{pack_id}_{int(time.time() * 1000)}_{n}.png"
    try:
        supabase.storage.from_("avatars").upload(path, png, file_options={"content-type": "image/png"})
        url = supabase.storage.from_("avatars").get_public_url(path)
        r = supabase.table("emoji_items").insert({"pack_id": pack_id, "sort_no": n, "url": url}).execute().data
    except Exception as e:
        print(f"[emoji] add {e!r}"); return None, "Не удалось загрузить"
    return (r[0] if r else None), None


def delete_pack(pack_id):
    supabase.table("emoji_packs").delete().eq("id", pack_id).execute()
    with _lock: _url_cache.clear(); _status["t"] = 0.0


def list_packs():
    packs = supabase.table("emoji_packs").select("id, name, created_at").order("id", desc=True).limit(MAX_PACKS).execute().data or []
    cnt = {}
    for r in supabase.table("emoji_items").select("pack_id").limit(50000).execute().data or []:
        cnt[r["pack_id"]] = cnt.get(r["pack_id"], 0) + 1
    for p in packs: p["count"] = cnt.get(p["id"], 0)
    return packs


def url_of(eid):
    now = time.time()
    with _lock:
        c = _url_cache.get(eid)
        if c and now - c[1] < 3600: return c[0]
    try: r = supabase.table("emoji_items").select("url").eq("id", eid).limit(1).execute().data
    except Exception as e:
        print(f"[emoji] url {e!r}"); return None
    u = r[0]["url"] if r else None
    if u:
        with _lock:
            if len(_url_cache) > 5000: _url_cache.clear()
            _url_cache[eid] = (u, now)
    return u


def pack_view(eid=None, pack_id=None, uid=None):
    """Набор по ID эмодзи или ID набора: название, эмодзи, сохранён ли у uid."""
    if pack_id is None:
        r = supabase.table("emoji_items").select("pack_id").eq("id", eid).limit(1).execute().data
        if not r: return None
        pack_id = r[0]["pack_id"]
    p = supabase.table("emoji_packs").select("id, name").eq("id", pack_id).limit(1).execute().data
    if not p: return None
    items = supabase.table("emoji_items").select("id, url").eq("pack_id", pack_id).order("sort_no").limit(MAX_ITEMS).execute().data or []
    saved = False
    if uid:
        saved = bool(supabase.table("emoji_saved").select("pack_id").eq("user_id", uid).eq("pack_id", pack_id).limit(1).execute().data)
    return {"id": p[0]["id"], "name": p[0]["name"], "items": [{"id": i["id"]} for i in items], "saved": saved}


def set_saved(uid, pack_id, on):
    if on:
        if not supabase.table("emoji_packs").select("id").eq("id", pack_id).limit(1).execute().data: return "Набор не найден"
        if (supabase.table("emoji_saved").select("pack_id", count="exact").eq("user_id", uid).limit(1).execute().count or 0) >= MAX_SAVED: return "Слишком много сохранённых наборов"
        supabase.table("emoji_saved").upsert({"user_id": uid, "pack_id": pack_id}).execute()
    else:
        supabase.table("emoji_saved").delete().eq("user_id", uid).eq("pack_id", pack_id).execute()
    return None


def mine(uid):
    ids = [r["pack_id"] for r in supabase.table("emoji_saved").select("pack_id").eq("user_id", uid).order("saved_at", desc=True).limit(MAX_SAVED).execute().data or []]
    return [v for v in (pack_view(pack_id=i) for i in ids) if v]


def others(uid, limit=30):
    """Наборы, которые у uid ещё не сохранены (чтобы первый набор можно было открыть и сохранить без отправленных эмодзи)."""
    saved = {r["pack_id"] for r in supabase.table("emoji_saved").select("pack_id").eq("user_id", uid).limit(MAX_SAVED).execute().data or []}
    ids = [p["id"] for p in supabase.table("emoji_packs").select("id").order("id", desc=True).limit(limit + len(saved)).execute().data or [] if p["id"] not in saved][:limit]
    return [v for v in (pack_view(pack_id=i) for i in ids) if v and v["items"]]


def set_status(uid, eid):
    if eid is None:
        supabase.table("emoji_status").delete().eq("user_id", uid).execute()
    else:
        if not url_of(eid): return "Эмодзи не найден"
        supabase.table("emoji_status").upsert({"user_id": uid, "emoji_id": eid}).execute()
    with _lock: _status["t"] = 0.0
    return None


def _status_map():
    now = time.time()
    with _lock:
        if now - _status["t"] < 15: return _status["map"]
    try: m = {r["user_id"]: r["emoji_id"] for r in supabase.table("emoji_status").select("user_id, emoji_id").limit(5000).execute().data or []}
    except Exception as e:
        print(f"[emoji] status {e!r}"); m = {}
    with _lock: _status["map"] = m; _status["t"] = now
    return m


def annotate(obj, depth=0):
    """Пользователю (id, role, verified) дописывает status_emoji (ID эмодзи в конце имени), если он поставил."""
    if depth > 6: return obj
    if isinstance(obj, dict):
        if "verified" in obj and "role" in obj and _is_id(obj.get("id")):
            e = _status_map().get(obj["id"])
            if e: obj["status_emoji"] = e
        for v in obj.values():
            if isinstance(v, (dict, list)): annotate(v, depth + 1)
    elif isinstance(obj, list):
        for v in obj:
            if isinstance(v, (dict, list)): annotate(v, depth + 1)
    return obj
