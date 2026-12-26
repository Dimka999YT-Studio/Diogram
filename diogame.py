"""Dio Game (@Games, аккаунт id 1000027): «угадай по фото и фактам». Одиночный режим: забег до 5 вопросов по возрастанию уровня.
Вопросы в таблице dio_questions (миграция 20261226_dio_game.sql), правильные ответы клиенту не отдаются, проверка только на сервере.
Очки за вопрос = сколько фактов ещё не открыто + 1 (угадал по первому из n фактов = n очков)."""
import base64
import io
import random
import re
import secrets
import unicodedata

from PIL import Image

from db import supabase

BOT_ID = 1000027
RUN_LEN = 5
MAX_FACTS = 5
INVITE_TEXT = ("🎮 Dio Game\n\nУгадай по фото и подсказкам, кто или что это! Чем меньше подсказок открыл, тем больше очков. "
               "Играй один или с друзьями в команде.")

_STRIP = re.compile(r"[\s\-_.,!?:;'\"«»()\[\]{}/\\|]+")


def norm(s):
    """Приводим ответ к виду для сравнения: регистр, ё=е, без пробелов и знаков."""
    s = unicodedata.normalize("NFKC", str(s or "")).casefold().replace("ё", "е")
    return _STRIP.sub("", s)[:80]


def _lev1(a, b):
    """True, если слова различаются не больше чем одной правкой (опечатка)."""
    if a == b: return True
    if abs(len(a) - len(b)) > 1: return False
    if len(a) == len(b): return sum(x != y for x, y in zip(a, b)) <= 1
    if len(a) > len(b): a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]: i += 1
    return a[i:] == b[i + 1:]


def is_correct(text, answers):
    t = norm(text)
    if not t: return False
    for a in answers or []:
        n = norm(a)
        if not n: continue
        if t == n: return True
        if len(n) >= 6 and _lev1(t, n): return True   # одна опечатка допустима только у длинных ответов
    return False


def points(opened, total):
    return max(1, total - opened + 1)


def _q(qid):
    r = supabase.table("dio_questions").select("*").eq("id", qid).limit(1).execute().data
    return r[0] if r else None


def _view(q, opened):
    """Что видит игрок: фото, категория, открытые факты. Ответы не отдаём."""
    facts = q["facts"] or []
    return {"id": q["id"], "category": q["category"], "photo": q.get("photo_url"), "facts": facts[:opened],
            "total": len(facts), "points": points(opened, len(facts))}


def pick_questions(mode="solo"):
    """До RUN_LEN активных вопросов режима, по возрастанию уровня (внутри уровня случайно)."""
    lv = "level_solo" if mode == "solo" else "level_team"
    rows = supabase.table("dio_questions").select("id," + lv + ",facts").eq("active", True).contains("modes", [mode]).execute().data or []
    rows = [r for r in rows if r.get(lv) is not None and r.get("facts")]
    random.shuffle(rows)
    rows.sort(key=lambda r: r[lv])
    return [r["id"] for r in rows[:RUN_LEN]]


def start_solo(uid):
    ids = pick_questions("solo")
    if not ids: return None, "Вопросов пока нет"
    run = supabase.table("dio_runs").insert({"user_id": uid, "qids": ids}).execute().data[0]
    return _state(run), None


def _run(uid, rid):
    r = supabase.table("dio_runs").select("*").eq("id", rid).eq("user_id", uid).limit(1).execute().data
    return r[0] if r else None


def _state(run, last=None):
    out = {"run": run["id"], "score": run["score"], "solved": run["solved"], "index": run["idx"], "count": len(run["qids"]), "finished": run["finished"]}
    if last: out["last"] = last
    if not run["finished"]:
        q = _q(run["qids"][run["idx"]])
        out["question"] = _view(q, run["opened"]) if q else None
    return out


def _advance(run, gained, solved, last):
    """Следующий вопрос или конец забега. Условное обновление (по idx/opened) защищает от двойного запроса."""
    nxt = run["idx"] + 1
    done = nxt >= len(run["qids"])
    upd = {"score": run["score"] + gained, "solved": run["solved"] + (1 if solved else 0), "idx": nxt if not done else run["idx"], "opened": 1, "finished": done}
    r = supabase.table("dio_runs").update(upd).eq("id", run["id"]).eq("idx", run["idx"]).eq("opened", run["opened"]).eq("finished", False).execute().data
    if not r: return None
    return _state(r[0], last)


def answer(uid, rid, text):
    run = _run(uid, rid)
    if not run: return None, "Забег не найден"
    if run["finished"]: return _state(run), None
    q = _q(run["qids"][run["idx"]])
    if not q: return None, "Вопрос недоступен"
    total = len(q["facts"] or [])
    if is_correct(text, q["answers"]):
        gained = points(run["opened"], total)
        st = _advance(run, gained, True, {"correct": True, "gained": gained, "answer": (q["answers"] or [""])[0]})
        return (st, None) if st else (None, "Повтори ещё раз")
    if run["opened"] >= total:   # подсказки кончились
        st = _advance(run, 0, False, {"correct": False, "failed": True, "answer": (q["answers"] or [""])[0]})
        return (st, None) if st else (None, "Повтори ещё раз")
    r = supabase.table("dio_runs").update({"opened": run["opened"] + 1}).eq("id", run["id"]).eq("opened", run["opened"]).eq("finished", False).execute().data
    if not r: return None, "Повтори ещё раз"
    return _state(r[0], {"correct": False}), None


def hint(uid, rid):
    """«Подсказка»: открыть следующий факт, не угадывая. Если факты кончились, вопрос засчитывается как пропущенный."""
    run = _run(uid, rid)
    if not run: return None, "Забег не найден"
    if run["finished"]: return _state(run), None
    q = _q(run["qids"][run["idx"]])
    if not q: return None, "Вопрос недоступен"
    total = len(q["facts"] or [])
    if run["opened"] >= total:
        st = _advance(run, 0, False, {"correct": False, "failed": True, "answer": (q["answers"] or [""])[0]})
        return (st, None) if st else (None, "Повтори ещё раз")
    r = supabase.table("dio_runs").update({"opened": run["opened"] + 1}).eq("id", run["id"]).eq("opened", run["opened"]).eq("finished", False).execute().data
    if not r: return None, "Повтори ещё раз"
    return _state(r[0]), None


def best(uid):
    r = supabase.table("dio_runs").select("score").eq("user_id", uid).eq("finished", True).order("score", desc=True).limit(1).execute().data
    return r[0]["score"] if r else 0


def info(uid):
    n = len(pick_questions("solo"))
    return {"best": best(uid), "questions": n, "run_len": RUN_LEN}


# ---- загрузка фото владельцем (бот / админка) ----
def save_photo(raw, qid=None):
    """Картинка (байты) в бакет avatars/diogame/. Без qid создаётся черновик (active=false). Возвращает вопрос."""
    try:
        img = Image.open(io.BytesIO(raw)); img.verify(); img = Image.open(io.BytesIO(raw))
        img.thumbnail((900, 900)); out = io.BytesIO()
        img.convert("RGB").save(out, format="JPEG", quality=86, optimize=True)
    except Exception:
        return None, "Это не картинка"
    name = f"diogame/{secrets.token_hex(10)}.jpg"
    try:
        supabase.storage.from_("avatars").upload(name, out.getvalue(), file_options={"content-type": "image/jpeg"})
        url = supabase.storage.from_("avatars").get_public_url(name)
    except Exception as e:
        print(f"[diogame photo] {e!r}"); return None, "Не удалось сохранить фото"
    if qid:
        r = supabase.table("dio_questions").update({"photo_url": url}).eq("id", qid).execute().data
        if not r: return None, "Вопрос не найден"
        return r[0], None
    return supabase.table("dio_questions").insert({"photo_url": url, "active": False}).execute().data[0], None


def list_questions():
    rows = supabase.table("dio_questions").select("id,category,modes,level_solo,level_team,active,photo_url,answers").order("id").execute().data or []
    return [{"id": r["id"], "category": r["category"], "modes": r["modes"], "level_solo": r["level_solo"], "level_team": r["level_team"],
             "active": r["active"], "has_photo": bool(r["photo_url"]), "answer": (r["answers"] or [""])[0] if r["answers"] else ""} for r in rows]
