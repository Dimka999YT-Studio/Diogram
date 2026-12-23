"""DiogramD Music: песни загружают owner и developer, слушают все. SQL: supabase/migrations/20261224_music.sql.
Файлы лежат во втором проекте Supabase (тот же, что у видео: VIDEO_SUPABASE_URL / KEY / ANON, бакет music, публичный), метаданные и счётчик прослушиваний в основной базе.
Загрузка идёт напрямую из браузера по подписанной ссылке хранилища, потом клиент вызывает create, а сервер проверяет, что файл правда лежит в бакете.
Прослушивание засчитывает клиент после 30 секунд (серверного способа проверить нет), сервер ограничивает: один зачёт в час с человека на песню."""
import os
import secrets
import time

import videos
from db import supabase

UPLOADERS = ("owner", "developer")
BUCKET = "music"
AUDIO_EXT = {"audio/mpeg": "mp3", "audio/mp4": "m4a", "audio/aac": "aac", "audio/ogg": "ogg", "audio/wav": "wav", "audio/flac": "flac", "audio/webm": "weba"}
EXTS = tuple(AUDIO_EXT.values())
ALLOWED_MIME = list(AUDIO_EXT) + ["audio/mp3", "audio/x-m4a", "audio/x-wav", "audio/wave", "audio/x-flac", "image/jpeg"]
COVER_MAX = 400 * 1024
TITLE_MAX, ARTIST_MAX = 100, 100
PAGE = 30
try: MAX_MB = max(1, min(int(os.environ.get("MUSIC_MAX_MB", "25")), 200))
except ValueError: MAX_MB = 25
MAX_BYTES = MAX_MB * 1024 * 1024

_bucket_ok = False


def enabled(): return videos.enabled()


def can_upload(user): return enabled() and (user or {}).get("role") in UPLOADERS


def public_url(path):
    return videos._vc().storage.from_(BUCKET).get_public_url(path) if path else None


def _ensure_bucket():
    global _bucket_ok
    if _bucket_ok: return
    c = videos._vc()
    try:
        names = [getattr(b, "name", None) or (b.get("name") if isinstance(b, dict) else None) for b in c.storage.list_buckets()]
        if BUCKET not in names:
            c.storage.create_bucket(BUCKET, options={"public": True, "file_size_limit": MAX_BYTES, "allowed_mime_types": ALLOWED_MIME})
    except Exception as e:
        print(f"[music] bucket {e!r}")
    _bucket_ok = True


def upload_slot(uid, mime, size, with_cover=True):
    """Подписанные ссылки для прямой загрузки из браузера. Возвращает (данные, ошибка)."""
    if mime not in AUDIO_EXT: return None, "Нужен MP3, M4A, AAC, OGG, WAV или FLAC"
    if not isinstance(size, int) or size <= 0: return None, "Пустой файл"
    if size > MAX_BYTES: return None, f"Файл больше {MAX_MB} МБ"
    if not videos.ANON: return None, "Не задан VIDEO_SUPABASE_ANON"
    _ensure_bucket()
    stem = f"u{int(uid)}/{int(time.time())}_{secrets.token_hex(6)}"
    st = videos._vc().storage.from_(BUCKET)
    try:
        a = st.create_signed_upload_url(f"{stem}.{AUDIO_EXT[mime]}")
        c = st.create_signed_upload_url(f"{stem}.jpg") if with_cover else None
    except Exception as e:
        print(f"[music] slot {e!r}"); return None, "Хранилище музыки недоступно"
    def pick(r): return {"url": r.get("signed_url") or r.get("signedUrl"), "path": r.get("path"), "token": r.get("token")}
    return {"audio": pick(a), "cover": pick(c) if c else None, "max_bytes": MAX_BYTES, "apikey": videos.ANON}, None


def _meta(path):
    folder, _, name = path.rpartition("/")
    try: items = videos._vc().storage.from_(BUCKET).list(folder, {"limit": 20, "search": name}) or []
    except Exception as e:
        print(f"[music] list {e!r}"); return None
    for it in items:
        if it.get("name") == name:
            m = it.get("metadata") or {}
            return {"size": int(m.get("size") or 0), "mime": m.get("mimetype") or ""}
    return None


def _own_path(uid, path, exts):
    return isinstance(path, str) and path.startswith(f"u{int(uid)}/") and ".." not in path and path.rsplit(".", 1)[-1] in exts and path.count("/") == 1


def create(uid, title, artist, path, cover, duration=None):
    title = " ".join(str(title or "").split())[:TITLE_MAX]
    artist = " ".join(str(artist or "").split())[:ARTIST_MAX]
    if not title: return None, "Название обязательно"
    duration = duration if isinstance(duration, int) and 1 <= duration <= 36000 else None   # длину сообщает клиент, на показ она только для красоты
    if not _own_path(uid, path, EXTS): return None, "Неверный путь файла"
    if cover and not _own_path(uid, cover, ("jpg",)): cover = None
    m = _meta(path)
    if not m: return None, "Файл не найден в хранилище: загрузка не завершилась"
    if m["size"] <= 0 or m["size"] > MAX_BYTES: return None, f"Файл больше {MAX_MB} МБ"
    if cover:
        cm = _meta(cover)
        if not cm or cm["size"] > COVER_MAX: cover = None
    if supabase.table("music_tracks").select("id").eq("audio_path", path).limit(1).execute().data: return None, "Песня уже добавлена"
    try:
        r = supabase.table("music_tracks").insert({"author_id": uid, "title": title, "artist": artist, "audio_path": path, "cover_path": cover,
                                                   "mime": m["mime"] or "audio/mpeg", "size": m["size"], "duration": duration}).execute().data
    except Exception as e:
        print(f"[music] insert {e!r}"); r = None
    if not r: return None, "Не удалось сохранить"
    return r[0], None


def _pack(r):
    return {"id": r["id"], "author_id": r["author_id"], "title": r["title"], "artist": r.get("artist") or "", "plays": r.get("plays") or 0, "duration": r.get("duration"),
            "created_at": r["created_at"], "audio_url": public_url(r["audio_path"]), "cover_url": public_url(r.get("cover_path"))}


def feed(before=None, author=None):
    q = supabase.table("music_tracks").select("*").eq("deleted", False)
    if author: q = q.eq("author_id", author)
    if before: q = q.lt("id", before)
    return [_pack(r) for r in q.order("id", desc=True).limit(PAGE).execute().data or []]


def add_play(tid):
    """Возвращает новое число прослушиваний (None, если песни нет)."""
    try:
        r = supabase.rpc("music_play", {"p_id": tid}).execute().data
        if isinstance(r, list): r = r[0] if r else None
        return int(r) if r is not None else None
    except Exception as e:
        print(f"[music] play {e!r}"); return None


def remove(tid, user):
    """Удаляет песню (автор, owner или moderator): строка помечается, файлы убираются из хранилища."""
    r = supabase.table("music_tracks").select("*").eq("id", tid).eq("deleted", False).limit(1).execute().data
    if not r: return "Песня не найдена"
    t = r[0]
    if t["author_id"] != user["id"] and user.get("role") not in ("owner", "moderator"): return "Нет доступа"
    supabase.table("music_tracks").update({"deleted": True}).eq("id", tid).execute()
    try: videos._vc().storage.from_(BUCKET).remove([p for p in (t["audio_path"], t.get("cover_path")) if p])
    except Exception as e: print(f"[music] remove files {e!r}")
    return None
