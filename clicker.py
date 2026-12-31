"""Кликер (Dio Game): скины кнопки с фото. Фото присылает владелец через бота @DiogramRobot (таблица ck_skins,
миграция 20261231_clicker_skins.sql). Игрок видит скин, когда его уровень в кликере не меньше req_level (уровень считает клиент, на устройстве)."""
import io
import secrets

from PIL import Image

from db import supabase

MAX_SKINS = 60
MAX_LEVEL = 1000


def public_list():
    try:
        rows = supabase.table("ck_skins").select("id,name,photo_url,req_level").eq("active", True).order("req_level").order("id").execute().data or []
    except Exception as e:
        print(f"[clicker skins] {e!r}"); return []
    return [{"id": r["id"], "name": r["name"], "url": r["photo_url"], "req": r["req_level"]} for r in rows]


def admin_list():
    rows = supabase.table("ck_skins").select("id,name,photo_url,req_level,active").order("req_level").order("id").execute().data or []
    return [{"id": r["id"], "name": r["name"], "req": r["req_level"], "active": r["active"], "has_photo": bool(r["photo_url"])} for r in rows]


def _clean_name(s):
    return " ".join(str(s or "").split())[:30]


def _clean_level(v, default=1):
    try: n = int(v)
    except Exception: return default
    return max(1, min(MAX_LEVEL, n))


def _process(raw):
    """Квадрат 256 px, PNG с прозрачностью."""
    try:
        img = Image.open(io.BytesIO(raw)); img.verify(); img = Image.open(io.BytesIO(raw)).convert("RGBA")
        w, h = img.size; s = min(w, h)
        img = img.crop(((w - s) // 2, (h - s) // 2, (w - s) // 2 + s, (h - s) // 2 + s)).resize((256, 256), Image.LANCZOS)
        out = io.BytesIO(); img.save(out, format="PNG", optimize=True)
        return out.getvalue()
    except Exception:
        return None


def _upload(raw):
    png = _process(raw)
    if not png: return None, "Это не картинка"
    name = f"clicker/{secrets.token_hex(10)}.png"
    try:
        supabase.storage.from_("avatars").upload(name, png, file_options={"content-type": "image/png"})
        return supabase.storage.from_("avatars").get_public_url(name), None
    except Exception as e:
        print(f"[clicker photo] {e!r}"); return None, "Не удалось сохранить фото"


def add(raw, name, level):
    n = supabase.table("ck_skins").select("id", count="exact").execute().count or 0
    if n >= MAX_SKINS: return None, f"Уже {MAX_SKINS} скинов"
    url, err = _upload(raw)
    if err: return None, err
    row = supabase.table("ck_skins").insert({"name": _clean_name(name) or "Скин", "photo_url": url, "req_level": _clean_level(level), "active": True}).execute().data[0]
    return {"id": row["id"], "name": row["name"], "req": row["req_level"]}, None


def update(sid, name=None, level=None, active=None, raw=None):
    upd = {}
    if name is not None:
        nm = _clean_name(name)
        if not nm: return "Название пустое"
        upd["name"] = nm
    if level is not None: upd["req_level"] = _clean_level(level)
    if active is not None: upd["active"] = bool(active)
    if raw is not None:
        url, err = _upload(raw)
        if err: return err
        upd["photo_url"] = url
    if not upd: return "Нечего менять"
    r = supabase.table("ck_skins").update(upd).eq("id", sid).execute().data
    return None if r else "Скин не найден"


def delete(sid):
    supabase.table("ck_skins").delete().eq("id", sid).execute()
