"""Dio Game (@Games, аккаунт id 1000027): «угадай по фото и фактам». Одиночный режим: забег до 5 вопросов по возрастанию уровня.
Вопросы в таблице dio_questions (миграция 20261226_dio_game.sql), правильные ответы клиенту не отдаются, проверка только на сервере.
Очки за вопрос = сколько фактов ещё не открыто + 1 (угадал по первому из n фактов = n очков)."""
import base64
import io
import random
import re
import secrets
import threading
import time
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


def solved_ids(uids, mode):
    """Вопросы, которые уже прошёл хоть один из игроков (пройденный вопрос больше не выпадает). Без таблицы пусто."""
    try:
        rows = supabase.table("dio_solved").select("qid").eq("mode", mode).in_("user_id", list(uids)).execute().data or []
        return {r["qid"] for r in rows}
    except Exception as e:
        print(f"[diogame solved] {e!r}"); return set()


def record_solved(uids, qid, mode):
    try:
        supabase.table("dio_solved").upsert([{"user_id": u, "qid": qid, "mode": mode} for u in uids], on_conflict="user_id,qid,mode").execute()
    except Exception as e:
        print(f"[diogame record] {e!r}")


def pick_questions(mode="solo", uids=()):
    """До RUN_LEN активных вопросов режима, по возрастанию уровня (внутри уровня случайно), без уже пройденных."""
    lv = "level_solo" if mode == "solo" else "level_team"
    rows = supabase.table("dio_questions").select("id," + lv + ",facts").eq("active", True).contains("modes", [mode]).execute().data or []
    rows = [r for r in rows if r.get(lv) is not None and r.get("facts")]
    if uids:
        done = solved_ids(uids, mode)
        rows = [r for r in rows if r["id"] not in done]
    random.shuffle(rows)
    rows.sort(key=lambda r: r[lv])
    return [r["id"] for r in rows[:RUN_LEN]]


def total_questions(mode):
    lv = "level_solo" if mode == "solo" else "level_team"
    rows = supabase.table("dio_questions").select("id," + lv + ",facts").eq("active", True).contains("modes", [mode]).execute().data or []
    return len([r for r in rows if r.get(lv) is not None and r.get("facts")])


def start_solo(uid):
    ids = pick_questions("solo", [uid])
    if not ids: return None, ("Ты прошёл все вопросы! Новые скоро 🎉" if total_questions("solo") else "Вопросов пока нет")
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
        record_solved([uid], q["id"], "solo")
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
    n = len(pick_questions("solo", [uid]))
    total = total_questions("solo")
    return {"best": best(uid), "questions": n, "all_done": total > 0 and n == 0, "total": total, "run_len": RUN_LEN,
            "team_questions": len(pick_questions("team", [uid])), "team": team_of(uid)}


# ---- командный режим: 2-5 игроков, всё в памяти процесса (как лобби карты; при нескольких воркерах не работает) ----
TEAM_MIN, TEAM_MAX = 2, 5
TEAM_AWAY = 45          # секунд без опроса, и игрока убирают из команды
TEAM_TTL = 1800         # команда без активности живёт не дольше
_tlock = threading.RLock()
_TEAMS = {}             # код -> команда
_USER_TEAM = {}         # user_id -> код
_CODE_CH = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _new_code():
    for _ in range(50):
        c = "".join(secrets.choice(_CODE_CH) for _ in range(4))
        if c not in _TEAMS: return c
    return None


def _gc():
    now = time.time()
    for code, t in list(_TEAMS.items()):
        for uid, m in list(t["members"].items()):
            if now - m["seen"] > TEAM_AWAY: _drop(t, uid)
        if code in _TEAMS and (not t["members"] or now - t["touched"] > TEAM_TTL):
            for uid in list(t["members"]): _USER_TEAM.pop(uid, None)
            _TEAMS.pop(code, None)


def _drop(t, uid):
    t["members"].pop(uid, None); _USER_TEAM.pop(uid, None)
    if t["leader"] == uid and t["members"]: t["leader"] = next(iter(t["members"]))
    if t["state"] == "play" and len(t["members"]) < 1: t["state"] = "done"


def team_of(uid):
    with _tlock:
        return _USER_TEAM.get(uid)


def _tview(t, uid):
    out = {"code": t["code"], "state": t["state"], "leader": t["leader"], "you": uid, "min": TEAM_MIN, "max": TEAM_MAX,
           "members": [{"id": u, "name": m["name"]} for u, m in t["members"].items()],
           "score": t["score"], "solved": t["solved"], "index": t["idx"], "count": len(t["qids"]), "seq": t["seq"], "last": t["last"]}
    if t["state"] == "play":
        q = _q(t["qids"][t["idx"]])
        out["question"] = _view(q, t["opened"]) if q else None
    return out


def team_create(uid, name):
    with _tlock:
        _gc()
        if uid in _USER_TEAM: return None, "Ты уже в команде"
        if len(_TEAMS) >= 200: return None, "Сейчас слишком много команд, попробуй позже"
        code = _new_code()
        if not code: return None, "Не получилось создать команду"
        now = time.time()
        t = {"code": code, "leader": uid, "members": {uid: {"name": name[:40], "seen": now}}, "state": "lobby", "qids": [], "idx": 0, "opened": 1,
             "score": 0, "solved": 0, "seq": 0, "last": None, "touched": now}
        _TEAMS[code] = t; _USER_TEAM[uid] = code
        return _tview(t, uid), None


def team_join(uid, name, code):
    with _tlock:
        _gc()
        code = str(code or "").strip().upper()[:4]
        if uid in _USER_TEAM and _USER_TEAM[uid] != code: return None, "Ты уже в другой команде, сначала выйди"
        t = _TEAMS.get(code)
        if not t: return None, "Команда с таким кодом не найдена"
        if uid in t["members"]:
            t["members"][uid]["seen"] = time.time(); return _tview(t, uid), None
        if t["state"] != "lobby": return None, "Игра уже идёт"
        if len(t["members"]) >= TEAM_MAX: return None, "В команде уже %d человек" % TEAM_MAX
        t["members"][uid] = {"name": name[:40], "seen": time.time()}; _USER_TEAM[uid] = code; t["touched"] = time.time()
        return _tview(t, uid), None


def team_leave(uid):
    with _tlock:
        code = _USER_TEAM.get(uid); t = _TEAMS.get(code)
        if t: _drop(t, uid)
        _USER_TEAM.pop(uid, None)
        if t is not None and not t["members"]: _TEAMS.pop(code, None)
        return {"ok": True}


def team_state(uid):
    with _tlock:
        _gc()
        t = _TEAMS.get(_USER_TEAM.get(uid))
        if not t or uid not in t["members"]: _USER_TEAM.pop(uid, None); return None
        t["members"][uid]["seen"] = time.time()
        return _tview(t, uid)


def team_start(uid):
    with _tlock:
        t = _TEAMS.get(_USER_TEAM.get(uid))
        if not t: return None, "Ты не в команде"
        if t["leader"] != uid: return None, "Начать игру может только создатель команды"
        if t["state"] != "lobby": return None, "Игра уже идёт"
        if len(t["members"]) < TEAM_MIN: return None, "Нужно минимум %d игрока" % TEAM_MIN
        ids = pick_questions("team", list(t["members"]))
        if not ids: return None, ("Вы всей командой уже прошли все вопросы! Новые скоро 🎉" if total_questions("team") else "Командных вопросов пока нет")
        t.update(state="play", qids=ids, idx=0, opened=1, score=0, solved=0, last=None, touched=time.time()); t["seq"] += 1
        return _tview(t, uid), None


def _tadvance(t, last):
    t["seq"] += 1; t["last"] = dict(last, seq=t["seq"])
    t["idx"] += 1; t["opened"] = 1
    if t["idx"] >= len(t["qids"]): t["idx"] = len(t["qids"]) - 1; t["state"] = "done"


def team_answer(uid, text):
    with _tlock:
        t = _TEAMS.get(_USER_TEAM.get(uid))
        if not t or t["state"] != "play": return None, "Игра не идёт"
        t["touched"] = time.time(); t["members"][uid]["seen"] = time.time()
        q = _q(t["qids"][t["idx"]])
        if not q: return None, "Вопрос недоступен"
        total = len(q["facts"] or []); who = t["members"][uid]["name"]; ans = (q["answers"] or [""])[0]
        if is_correct(text, q["answers"]):
            gained = points(t["opened"], total)
            t["score"] += gained; t["solved"] += 1
            record_solved(list(t["members"]), q["id"], "team")
            _tadvance(t, {"correct": True, "gained": gained, "answer": ans, "who": who})
        elif t["opened"] >= total:
            _tadvance(t, {"correct": False, "failed": True, "answer": ans, "who": who})
        else:
            t["opened"] += 1; t["seq"] += 1; t["last"] = {"correct": False, "who": who, "seq": t["seq"]}
        return _tview(t, uid), None


def team_hint(uid):
    with _tlock:
        t = _TEAMS.get(_USER_TEAM.get(uid))
        if not t or t["state"] != "play": return None, "Игра не идёт"
        t["touched"] = time.time(); t["members"][uid]["seen"] = time.time()
        q = _q(t["qids"][t["idx"]])
        if not q: return None, "Вопрос недоступен"
        total = len(q["facts"] or [])
        if t["opened"] >= total: _tadvance(t, {"correct": False, "failed": True, "answer": (q["answers"] or [""])[0], "who": t["members"][uid]["name"]})
        else: t["opened"] += 1; t["seq"] += 1; t["last"] = None
        return _tview(t, uid), None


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


def set_active(qid, on):
    q = _q(qid)
    if not q: return None, "Вопрос не найден"
    if on and (not q["answers"] or not q["facts"]): return None, "Сначала нужны ответы и факты"
    supabase.table("dio_questions").update({"active": bool(on)}).eq("id", qid).execute()
    return True, None


def list_questions():
    rows = supabase.table("dio_questions").select("id,category,modes,level_solo,level_team,active,photo_url,answers,facts").order("id").execute().data or []
    return [{"id": r["id"], "category": r["category"], "modes": r["modes"], "level_solo": r["level_solo"], "level_team": r["level_team"],
             "active": r["active"], "has_photo": bool(r["photo_url"]), "photo": r["photo_url"], "facts": len(r.get("facts") or []), "answer": (r["answers"] or [""])[0] if r["answers"] else ""} for r in rows]
