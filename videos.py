"""Раздел «Видео». SQL: supabase/migrations/20261208_videos.sql.
Файлы роликов лежат во втором проекте Supabase (бакет videos, публичный), метаданные, лайки и подписки в основной базе.
Переменные окружения: VIDEO_SUPABASE_URL, VIDEO_SUPABASE_KEY (service_role второго проекта; пусто = раздел выключен) и VIDEO_SUPABASE_ANON (его публичный anon/publishable ключ для загрузки из браузера),
VIDEO_MAX_MB (по умолчанию 50, не больше лимита файла в хранилище второго проекта).
Загружают пока только owner и developer (UPLOADERS). Загрузка идёт напрямую из браузера по подписанной ссылке хранилища
(сервер Diogram большие файлы не пропускает), потом клиент вызывает create, а сервер проверяет, что файл правда лежит в бакете."""
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time

from db import supabase

UPLOADERS = ("owner", "developer")
BUCKET = "videos"
MIME_EXT = {"video/mp4": "mp4", "video/webm": "webm"}
POSTER_MIME = "image/jpeg"
POSTER_MAX = 400 * 1024
TITLE_MAX, DESCR_MAX = 100, 1000
PAGE = 20
SHORT_FREE_SEC = 60      # до этой длины Short бесплатный
SHORT_MAX_SEC = 120
SHORT_EXTRA_DI = 5       # Di за каждую секунду сверх бесплатных
URL = os.environ.get("VIDEO_SUPABASE_URL", "").strip().rstrip("/")
KEY = os.environ.get("VIDEO_SUPABASE_KEY", "").strip()
ANON = os.environ.get("VIDEO_SUPABASE_ANON", "").strip()   # публичный (publishable/anon) ключ второго проекта: браузеру нужен для запроса загрузки
MB = 1024 * 1024
try: FREE_MB = max(1, min(int(os.environ.get("VIDEO_MAX_MB", "50")), 500))      # бесплатный размер
except ValueError: FREE_MB = 50
try: MAX_MB = max(FREE_MB, min(int(os.environ.get("VIDEO_HARD_MB", "250")), 1000))   # больше нельзя ни за какие Di
except ValueError: MAX_MB = max(FREE_MB, 250)
MB_DI = 1                 # Di за каждый МБ сверх бесплатного размера
FREE_BYTES = FREE_MB * MB
MAX_BYTES = MAX_MB * MB

_lock = threading.Lock()
_client = None
_bucket_ok = False


def enabled(): return bool(URL and KEY)


def host_url(): return URL if enabled() else ""


def _vc():
    global _client
    with _lock:
        if _client is None:
            from supabase import create_client
            _client = create_client(URL, KEY)
        return _client


def _ensure_bucket():
    """Создаёт публичный бакет во втором проекте, если его ещё нет."""
    global _bucket_ok
    if _bucket_ok: return
    c = _vc()
    try:
        names = [getattr(b, "name", None) or (b.get("name") if isinstance(b, dict) else None) for b in c.storage.list_buckets()]
        if BUCKET not in names:
            c.storage.create_bucket(BUCKET, options={"public": True, "file_size_limit": MAX_BYTES, "allowed_mime_types": list(MIME_EXT) + [POSTER_MIME]})
        else:   # бакет мог быть создан со старым лимитом (50 МБ): поднимаем до текущего
            try: c.storage.update_bucket(BUCKET, options={"public": True, "file_size_limit": MAX_BYTES, "allowed_mime_types": list(MIME_EXT) + [POSTER_MIME]})
            except Exception as e: print(f"[videos] update_bucket {e!r}")
    except Exception as e:
        print(f"[videos] bucket {e!r}")
    _bucket_ok = True


def short_fee(duration):
    """Доплата в Di за Short: SHORT_EXTRA_DI за каждую секунду сверх SHORT_FREE_SEC."""
    return max(0, int(duration or 0) - SHORT_FREE_SEC) * SHORT_EXTRA_DI


def size_fee(size):
    """Доплата в Di за размер: MB_DI за каждый начатый МБ сверх FREE_MB."""
    size = int(size or 0)
    return 0 if size <= FREE_BYTES else -(-(size - FREE_BYTES) // MB) * MB_DI


def upload_fee(kind, duration, size):
    """Полная доплата за ролик: Short по секундам плюс размер сверх бесплатного."""
    return (short_fee(duration) if kind == "short" else 0) + size_fee(size)


def can_upload(user): return enabled() and (user or {}).get("role") in UPLOADERS


def public_url(path):
    return _vc().storage.from_(BUCKET).get_public_url(path) if path else None


def upload_slot(uid, mime, size, with_poster=True, kind="video"):
    """Подписанные ссылки для прямой загрузки из браузера. Возвращает (данные, ошибка)."""
    if mime not in MIME_EXT: return None, "Только MP4 или WebM"
    if not isinstance(size, int) or size <= 0: return None, "Пустой файл"
    if size > MAX_BYTES: return None, f"Файл больше {MAX_MB} МБ"
    if kind == "short" and size > FREE_BYTES: return None, f"Short не больше {FREE_MB} МБ"
    if not ANON: return None, "Не задан VIDEO_SUPABASE_ANON"
    _ensure_bucket()
    stem = f"u{int(uid)}/{int(time.time())}_{secrets.token_hex(6)}"
    st = _vc().storage.from_(BUCKET)
    try:
        v = st.create_signed_upload_url(f"{stem}.{MIME_EXT[mime]}")
        p = st.create_signed_upload_url(f"{stem}.jpg") if with_poster else None
    except Exception as e:
        print(f"[videos] slot {e!r}"); return None, "Хранилище видео недоступно"
    def pick(r): return {"url": r.get("signed_url") or r.get("signedUrl"), "path": r.get("path"), "token": r.get("token")}
    return {"video": pick(v), "poster": pick(p) if p else None, "max_bytes": MAX_BYTES, "apikey": ANON, "fee": size_fee(size)}, None


def _meta(path):
    """Размер и тип файла в бакете (None, если файла нет)."""
    folder, _, name = path.rpartition("/")
    try: items = _vc().storage.from_(BUCKET).list(folder, {"limit": 20, "search": name}) or []
    except Exception as e:
        print(f"[videos] list {e!r}"); return None
    for it in items:
        if it.get("name") == name:
            m = it.get("metadata") or {}
            return {"size": int(m.get("size") or 0), "mime": m.get("mimetype") or ""}
    return None


def _ffmpeg():
    """Путь к ffmpeg: системный или из пакета imageio-ffmpeg (None, если нет)."""
    p = shutil.which("ffmpeg")
    if p: return p
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception: return None


def fix_audio(path, mime):
    """Telegram пережимает звук в HE-AAC (v1/v2): на части Android-телефонов такой ролик не играет («код 3»).
    Если в MP4 такой звук, перекодируем только его в обычный AAC-LC (видео копируется) и перезаписываем файл.
    Возвращает новый размер или None (ничего не менялось или не вышло: тогда остаётся исходный файл)."""
    if mime != "video/mp4": return None
    ff = _ffmpeg()
    if not ff: return None
    try:
        import urllib.request
        with urllib.request.urlopen(public_url(path), timeout=20) as r: data = r.read(FREE_BYTES + 1)
        if not data or len(data) > FREE_BYTES: return None      # большие файлы не перекодируем (память и время)
        with tempfile.TemporaryDirectory() as d:
            src, dst = os.path.join(d, "in.mp4"), os.path.join(d, "out.mp4")
            with open(src, "wb") as f: f.write(data)
            info = subprocess.run([ff, "-hide_banner", "-i", src], capture_output=True, text=True, timeout=15).stderr
            if not re.search(r"Audio: aac \(HE-AAC", info): return None
            res = subprocess.run([ff, "-hide_banner", "-loglevel", "error", "-y", "-i", src, "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy", "-c:a", "aac", "-profile:a", "aac_low",
                                  "-ar", "44100", "-b:a", "96k", "-movflags", "+faststart", dst], capture_output=True, text=True, timeout=25)
            if res.returncode != 0 or not os.path.exists(dst):
                print(f"[videos] fix_audio ffmpeg: {res.stderr[-300:]}"); return None
            with open(dst, "rb") as f: out = f.read()
        if not out or len(out) > FREE_BYTES: return None
        _vc().storage.from_(BUCKET).update(path, out, {"content-type": "video/mp4", "cache-control": "3600"})
        print(f"[videos] звук HE-AAC перекодирован в AAC-LC: {path} {len(data)} -> {len(out)}")
        return len(out)
    except Exception as e:
        print(f"[videos] fix_audio {e!r}"); return None


def _own_path(uid, path, exts):
    return isinstance(path, str) and path.startswith(f"u{int(uid)}/") and ".." not in path and path.rsplit(".", 1)[-1] in exts and path.count("/") == 1


def create(uid, title, descr, path, poster, kind="video", duration=None, spend=None, refund=None, probe=None):
    """spend(amount, text) -> (ok, err), refund(amount, text) -> bool: списание и возврат доплаты за Short; probe(path, mime) -> секунды | None: длина из самого файла."""
    title = " ".join(str(title or "").split())[:TITLE_MAX]
    descr = str(descr or "").strip()[:DESCR_MAX]
    if not title: return None, "Название обязательно"
    kind = "short" if kind == "short" else "video"
    duration = duration if isinstance(duration, int) and 1 <= duration <= 36000 else None   # длину сообщает клиент, сервер её не проверяет
    if kind == "short" and (not duration or duration > SHORT_MAX_SEC): return None, f"Short не длиннее {SHORT_MAX_SEC} секунд"
    if not _own_path(uid, path, ("mp4", "webm")): return None, "Неверный путь файла"
    if poster and not _own_path(uid, poster, ("jpg",)): poster = None
    m = _meta(path)
    if not m: return None, "Файл не найден в хранилище: загрузка не завершилась"
    if m["size"] <= 0 or m["size"] > MAX_BYTES: return None, f"Файл больше {MAX_MB} МБ"
    mime = "video/webm" if path.endswith(".webm") else "video/mp4"
    if m["mime"] and m["mime"] not in MIME_EXT: return None, "Неверный тип файла"
    newsize = fix_audio(path, mime)
    if newsize: m["size"] = newsize
    fee = size_fee(m["size"])
    if kind == "short" and m["size"] > FREE_BYTES: return None, f"Short не больше {FREE_MB} МБ"
    if kind == "short":
        real = probe(path, mime) if probe else None
        if real: duration = int(real + 0.999)   # длина из файла важнее присланной клиентом
        if duration > SHORT_MAX_SEC: return None, f"Short не длиннее {SHORT_MAX_SEC} секунд"
        fee += short_fee(duration)
    if poster:
        pm = _meta(poster)
        if not pm or pm["size"] > POSTER_MAX: poster = None
    if supabase.table("videos").select("id").eq("video_path", path).limit(1).execute().data: return None, "Ролик уже добавлен"
    if fee and spend:
        ok, err = spend(fee, f"Доплата за ролик: {round(m['size'] / MB)} МБ" + (f", Short {duration} с" if kind == "short" else ""))
        if not ok: return None, err or "Недостаточно Di для доплаты"
    try:
        r = supabase.table("videos").insert({"author_id": uid, "title": title, "descr": descr, "video_path": path, "poster_path": poster, "mime": mime, "size": m["size"], "kind": kind, "duration": duration}).execute().data
    except Exception as e:
        print(f"[videos] insert {e!r}"); r = None
    if not r:
        if fee and refund and not refund(fee, "Возврат: Short не сохранился"): print(f"[videos] !!! возврат Di не прошёл: user={uid} fee={fee}")
        return None, "Не удалось сохранить" + (". Di возвращены." if fee else "")
    return r[0], None


def _decorate(rows, viewer_id):
    if not rows: return []
    ids = [r["id"] for r in rows]
    likes = {}
    for x in supabase.table("video_likes").select("video_id,user_id").in_("video_id", ids).limit(100000).execute().data or []:
        a = likes.setdefault(x["video_id"], [0, False]); a[0] += 1
        if x["user_id"] == viewer_id: a[1] = True
    authors = {r["author_id"] for r in rows}
    followed = {x["author_id"] for x in supabase.table("video_follows").select("author_id").eq("user_id", viewer_id).in_("author_id", list(authors)).execute().data or []}
    out = []
    for r in rows:
        lk = likes.get(r["id"], [0, False])
        out.append({"id": r["id"], "author_id": r["author_id"], "title": r["title"], "descr": r["descr"], "views": r["views"], "created_at": r["created_at"],
                    "likes": lk[0], "liked": lk[1], "following": r["author_id"] in followed, "mime": r["mime"], "size": r["size"], "kind": r.get("kind") or "video", "duration": r.get("duration"),
                    "video_url": public_url(r["video_path"]), "poster_url": public_url(r["poster_path"])})
    return out


def feed(viewer_id, mode="all", author=None, before=None, kind=None):
    q = supabase.table("videos").select("*").eq("deleted", False)
    if kind in ("video", "short"): q = q.eq("kind", kind)
    if mode == "subs":
        ids = [x["author_id"] for x in supabase.table("video_follows").select("author_id").eq("user_id", viewer_id).limit(2000).execute().data or []]
        if not ids: return []
        q = q.in_("author_id", ids)
    elif mode == "mine": q = q.eq("author_id", viewer_id)
    elif author: q = q.eq("author_id", author)
    if before: q = q.lt("id", before)
    return _decorate(q.order("id", desc=True).limit(PAGE).execute().data or [], viewer_id)


def one(viewer_id, vid):
    r = supabase.table("videos").select("*").eq("id", vid).eq("deleted", False).limit(1).execute().data
    return (_decorate(r, viewer_id) or [None])[0]


def set_like(vid, uid, on):
    if not supabase.table("videos").select("id").eq("id", vid).eq("deleted", False).limit(1).execute().data: return False
    if on: supabase.table("video_likes").upsert({"video_id": vid, "user_id": uid}).execute()
    else: supabase.table("video_likes").delete().eq("video_id", vid).eq("user_id", uid).execute()
    return True


def set_follow(author, uid, on):
    if author == uid: return "Нельзя подписаться на себя"
    if on: supabase.table("video_follows").upsert({"author_id": author, "user_id": uid}).execute()
    else: supabase.table("video_follows").delete().eq("author_id", author).eq("user_id", uid).execute()
    return None


def add_view(vid):
    try: supabase.rpc("video_view", {"p_id": vid}).execute()
    except Exception as e: print(f"[videos] view {e!r}")


def remove(vid, user):
    """Удаляет ролик (автор, owner или moderator): строка помечается, файлы убираются из хранилища."""
    r = supabase.table("videos").select("*").eq("id", vid).eq("deleted", False).limit(1).execute().data
    if not r: return "Видео не найдено"
    v = r[0]
    if v["author_id"] != user["id"] and user.get("role") not in ("owner", "moderator"): return "Нет доступа"
    supabase.table("videos").update({"deleted": True}).eq("id", vid).execute()
    try: _vc().storage.from_(BUCKET).remove([p for p in (v["video_path"], v.get("poster_path")) if p])
    except Exception as e: print(f"[videos] remove files {e!r}")
    return None


# Витринные подписчики по роли автора (прибавляются к настоящим, по решению владельца)
FOLLOWERS_BONUS = {"developer": 1_000_000, "owner": 93_000_000_000}


def author_stats(author, viewer_id):
    n = supabase.table("video_follows").select("user_id", count="exact").eq("author_id", author).limit(1).execute().count or 0
    try:
        from db import get_user_by_id
        n += FOLLOWERS_BONUS.get((get_user_by_id(author) or {}).get("role"), 0)
    except Exception as e: print(f"[videos] bonus {e!r}")
    return {"followers": n}
