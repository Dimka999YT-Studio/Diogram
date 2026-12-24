"""DiogramD Music: песни загружают owner и developer, слушают все. SQL: supabase/migrations/20261224_music.sql.
Файлы лежат во втором проекте Supabase (тот же, что у видео: VIDEO_SUPABASE_URL / KEY / ANON, бакет music, публичный), метаданные и счётчик прослушиваний в основной базе.
Загрузка идёт напрямую из браузера по подписанной ссылке хранилища, потом клиент вызывает create, а сервер проверяет, что файл правда лежит в бакете.
Прослушивание засчитывает клиент после 30 секунд (серверного способа проверить нет), сервер ограничивает: один зачёт в час с человека на песню.
Лайки (music_likes, счётчик music_tracks.likes обновляет SQL-функция music_like) и плейлисты (music_playlists + music_playlist_tracks, создают owner и developer, личные или для всех): миграция 20261225_music_likes_playlists.sql."""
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


def _pack(r, liked=()):
    return {"id": r["id"], "author_id": r["author_id"], "title": r["title"], "artist": r.get("artist") or "", "plays": r.get("plays") or 0, "duration": r.get("duration"),
            "likes": r.get("likes") or 0, "liked": r["id"] in liked,
            "created_at": r["created_at"], "audio_url": public_url(r["audio_path"]), "cover_url": public_url(r.get("cover_path"))}


def _liked_ids(uid, ids):
    """Какие из песен лайкнул человек (без таблицы лайков пусто)."""
    if not uid or not ids: return set()
    try: return {r["track_id"] for r in supabase.table("music_likes").select("track_id").eq("user_id", uid).in_("track_id", list(ids)).execute().data or []}
    except Exception as e:
        print(f"[music] liked {e!r}"); return set()


def _pack_rows(rows, uid):
    liked = _liked_ids(uid, [r["id"] for r in rows])
    return [_pack(r, liked) for r in rows]


def feed(before=None, author=None, uid=None):
    q = supabase.table("music_tracks").select("*").eq("deleted", False)
    if author: q = q.eq("author_id", author)
    if before: q = q.lt("id", before)
    return _pack_rows(q.order("id", desc=True).limit(PAGE).execute().data or [], uid)


def _tracks_in_order(ids, uid):
    """Живые песни из списка id в том же порядке."""
    if not ids: return []
    rows = {r["id"]: r for r in supabase.table("music_tracks").select("*").eq("deleted", False).in_("id", list(ids)).execute().data or []}
    return _pack_rows([rows[i] for i in ids if i in rows], uid)


LIKED_MAX = 200


def liked_feed(uid):
    """Песни, которые лайкнул человек: свежие лайки сверху."""
    try: ids = [r["track_id"] for r in supabase.table("music_likes").select("track_id").eq("user_id", uid).order("created_at", desc=True).limit(LIKED_MAX).execute().data or []]
    except Exception as e:
        print(f"[music] liked_feed {e!r}"); return []
    return _tracks_in_order(ids, uid)


def set_like(tid, uid, on):
    """Возвращает число лайков (None: песни нет или лайки недоступны)."""
    try:
        r = supabase.rpc("music_like", {"p_track": tid, "p_user": uid, "p_on": bool(on)}).execute().data
        if isinstance(r, list): r = r[0] if r else None
        r = int(r) if r is not None else None
        return None if r is None or r < 0 else r
    except Exception as e:
        print(f"[music] like {e!r}"); return None


# ===== плейлисты =====
PL_TITLE = 60
PL_MAX_USER = 50
PL_MAX_TRACKS = 500


def _pl_get(pid):
    r = supabase.table("music_playlists").select("*").eq("id", pid).limit(1).execute().data
    return r[0] if r else None


def _pl_visible(p, user): return bool(p) and (p["is_public"] or p["owner_id"] == user["id"])


def _pl_pack(p, n, owner_name, user):
    return {"id": p["id"], "title": p["title"], "public": bool(p["is_public"]), "owner_id": p["owner_id"], "owner_name": owner_name or "",
            "mine": p["owner_id"] == user["id"], "count": int(n or 0), "created_at": p["created_at"]}


def _owner_names(ids):
    try: rows = supabase.table("users").select("id,username,first_name").in_("id", list(set(ids))).execute().data or []
    except Exception as e:
        print(f"[music] names {e!r}"); return {}
    return {u["id"]: (u.get("first_name") or u.get("username") or "") for u in rows}


def playlists(user, track=None):
    """Публичные плейлисты всех и свои личные. Если задана песня track, у своих плейлистов есть флаг has (песня уже внутри)."""
    rows = supabase.table("music_playlists").select("*").or_(f"is_public.eq.true,owner_id.eq.{int(user['id'])}").order("id", desc=True).limit(200).execute().data or []
    if not rows: return []
    ids = [p["id"] for p in rows]
    counts = {}
    try:
        for c in supabase.rpc("music_playlist_counts", {"p_ids": ids}).execute().data or []: counts[c["playlist_id"]] = c["n"]
    except Exception as e: print(f"[music] counts {e!r}")
    names = _owner_names([p["owner_id"] for p in rows])
    has = set()
    if track:
        mine = [p["id"] for p in rows if p["owner_id"] == user["id"]]
        if mine:
            try: has = {r["playlist_id"] for r in supabase.table("music_playlist_tracks").select("playlist_id").eq("track_id", track).in_("playlist_id", mine).execute().data or []}
            except Exception as e: print(f"[music] has {e!r}")
    out = []
    for p in rows:
        d = _pl_pack(p, counts.get(p["id"]), names.get(p["owner_id"]), user)
        if track and d["mine"]: d["has"] = p["id"] in has
        out.append(d)
    return out


def playlist(user, pid):
    """Плейлист с песнями (None: нет или личный чужой)."""
    p = _pl_get(pid)
    if not _pl_visible(p, user): return None
    ids = [r["track_id"] for r in supabase.table("music_playlist_tracks").select("track_id").eq("playlist_id", pid).order("added_at").limit(PL_MAX_TRACKS).execute().data or []]
    tracks = _tracks_in_order(ids, user["id"])
    return {**_pl_pack(p, len(tracks), _owner_names([p["owner_id"]]).get(p["owner_id"]), user), "tracks": tracks}


def _clean_title(t): return " ".join(str(t or "").split())[:PL_TITLE]


def create_playlist(user, title, public, track=None):
    """Создают owner и developer. Возвращает (id, ошибка)."""
    if not can_upload(user): return None, "Плейлисты создают только владелец и разработчики"
    title = _clean_title(title)
    if not title: return None, "Напиши название плейлиста"
    n = supabase.table("music_playlists").select("id", count="exact").eq("owner_id", user["id"]).limit(1).execute().count or 0
    if n >= PL_MAX_USER: return None, f"Не больше {PL_MAX_USER} плейлистов"
    try: r = supabase.table("music_playlists").insert({"owner_id": user["id"], "title": title, "is_public": bool(public)}).execute().data
    except Exception as e:
        print(f"[music] pl create {e!r}"); r = None
    if not r: return None, "Не удалось создать (миграция применена?)"
    if track: set_playlist_track(user, r[0]["id"], track, True)
    return r[0]["id"], None


def update_playlist(user, pid, title=None, public=None):
    p = _pl_get(pid)
    if not p or p["owner_id"] != user["id"]: return "Плейлист не найден"
    patch = {}
    if title is not None:
        title = _clean_title(title)
        if not title: return "Напиши название плейлиста"
        patch["title"] = title
    if public is not None: patch["is_public"] = bool(public)
    if patch: supabase.table("music_playlists").update(patch).eq("id", pid).execute()
    return None


def delete_playlist(user, pid):
    p = _pl_get(pid)
    if not p: return "Плейлист не найден"
    if p["owner_id"] != user["id"] and user.get("role") not in ("owner", "moderator"): return "Нет доступа"
    supabase.table("music_playlists").delete().eq("id", pid).execute()
    return None


def set_playlist_track(user, pid, tid, on):
    p = _pl_get(pid)
    if not p or p["owner_id"] != user["id"]: return "Плейлист не найден"
    if on:
        if not supabase.table("music_tracks").select("id").eq("id", tid).eq("deleted", False).limit(1).execute().data: return "Песня не найдена"
        n = supabase.table("music_playlist_tracks").select("track_id", count="exact").eq("playlist_id", pid).limit(1).execute().count or 0
        if n >= PL_MAX_TRACKS: return f"В плейлисте не больше {PL_MAX_TRACKS} песен"
        supabase.table("music_playlist_tracks").upsert({"playlist_id": pid, "track_id": tid}, on_conflict="playlist_id,track_id", ignore_duplicates=True).execute()
    else:
        supabase.table("music_playlist_tracks").delete().eq("playlist_id", pid).eq("track_id", tid).execute()
    return None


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
