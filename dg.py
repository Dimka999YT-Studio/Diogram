"""DG coin для Telegram-игры Arrow Puzzle. SQL: supabase/migrations/20261219_dg_coin.sql.
Баланс DG, дневные лимиты и розыгрыши (колесо, кейс) живут здесь, по Telegram ID игрока: на телефоне подделать нельзя.
Игра приходит через её сервер (ключ X-Game-Key, tg_id из проверенной подписи Telegram initData), см. server.py /api/tg/dg/*.
Что реклама досмотрена, сообщает клиент (серверного подтверждения Adsgram нет), поэтому защита лимитами:
между «начал смотреть» и «досмотрел» должно пройти не меньше MIN_AD_SEC секунд, каждое действие и награда ограничены в день.
DG меняются на кристаллы бота @DiogramRobot (tgbot_add, это «заработанные» кристаллы). Блокировка в памяти процесса (один воркер gunicorn)."""
import json
import os
import secrets
import threading
import urllib.request
from datetime import datetime, timedelta, timezone

from db import supabase

MSK = timezone(timedelta(hours=3))
MIN_AD_SEC = 6            # минимум секунд на один ролик между ad_start и ad_done
AD_MAX_SEC = 900          # дольше этого ad_start считается устаревшим
EARN_ADS_PER_DG = 3       # 3 рекламы = 1 DG
EARN_DAILY_ADS = 15       # лимит реклам в день для «Заработать DG»
WHEEL_ADS = 5             # реклам до вращения колеса (1 вращение в день)
CASE_ADS = 5              # реклам до открытия бесплатного кейса (1 в день)
DG_TO_MILLI = 25          # 1 DG = 0,025 кристалла (кристаллы бота в тысячных)
MAX_EXCHANGE = 100000     # DG за один обмен
GAME_CRYSTALS = 10        # игровые кристаллы приза колеса (они в игре, не в боте)

# Приз: id, DG, кристаллы бота (тысячные), игровые кристаллы, шанс %, подпись. Сумма шансов 100.
WHEEL = [
    {"id": "dg5", "dg": 5, "milli": 0, "gc": 0, "chance": 15, "title": "5 DG"},
    {"id": "dg1", "dg": 1, "milli": 0, "gc": 0, "chance": 50, "title": "1 DG"},
    {"id": "gc10", "dg": 0, "milli": 0, "gc": GAME_CRYSTALS, "chance": 15, "title": "10 игровых кристаллов"},
    {"id": "cr100", "dg": 0, "milli": 100, "gc": 0, "chance": 10, "title": "0.100 кристалла для DiogramRobot"},
    {"id": "cr10", "dg": 0, "milli": 10, "gc": 0, "chance": 10, "title": "0.010 кристалла для DiogramRobot"},
]
CASE = [
    {"id": "cr40", "dg": 0, "milli": 40, "gc": 0, "chance": 10, "title": "0.040 кристалла для DiogramRobot"},
    {"id": "dg1", "dg": 1, "milli": 0, "gc": 0, "chance": 40, "title": "1 DG"},
    {"id": "dg2", "dg": 2, "milli": 0, "gc": 0, "chance": 50, "title": "2 DG"},
]
for _t in (WHEEL, CASE):
    assert sum(p["chance"] for p in _t) == 100

_lock = threading.Lock()
TG_BOT_TOKEN = os.environ.get("TG_BOT_TOKEN", "").strip()    # токен @DiogramRobot: уведомления об обмене (пусто = без уведомлений)


def _milli_text(m):
    return f"{m // 1000}.{m % 1000:03d}"


def _notify(tg, text):
    """Сообщение игроку от @DiogramRobot. Идёт в фоне, любой сбой (бот не запущен игроком, нет токена) на обмен не влияет."""
    if not TG_BOT_TOKEN: return
    def run():
        try:
            req = urllib.request.Request(f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage",
                                         data=json.dumps({"chat_id": tg, "text": text}).encode("utf-8"),
                                         headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=10).read()
        except Exception as e:
            print("[dg] уведомление не отправлено:", type(e).__name__)
    threading.Thread(target=run, daemon=True).start()
_PURPOSES = ("earn", "wheel", "case")


def _tg_id(v):
    return v if isinstance(v, int) and not isinstance(v, bool) and 0 < v < 2 ** 53 else None


def _today():
    return datetime.now(MSK).date().isoformat()


def _load(tg):
    """Строка игрока (создаётся при первом обращении); счётчики прошлых дней обнуляются."""
    rows = supabase.table("dg_players").select("*").eq("tg_id", tg).limit(1).execute().data or []
    if not rows:
        supabase.table("dg_players").upsert({"tg_id": tg}, on_conflict="tg_id", ignore_duplicates=True).execute()
        rows = supabase.table("dg_players").select("*").eq("tg_id", tg).limit(1).execute().data or []
    r = rows[0]
    if r.get("day") != _today():
        reset = {"day": _today(), "ads_earn": 0, "wheel_ads": 0, "wheel_done": False, "case_ads": 0, "case_done": False,
                 "ad_for": None, "ad_at": None}
        supabase.table("dg_players").update(reset).eq("tg_id", tg).execute()
        r.update(reset)
    return r


def _save(tg, **fields):
    fields["updated_at"] = datetime.now(timezone.utc).isoformat()
    supabase.table("dg_players").update(fields).eq("tg_id", tg).execute()


def _log(tg, kind, detail):
    try: supabase.table("dg_log").insert({"tg_id": tg, "kind": kind, "detail": detail}).execute()
    except Exception as e: print("[dg] журнал:", e)


def _view(r):
    return {
        "dg": r["dg"], "earn_ads": r["ads_earn"], "earn_limit": EARN_DAILY_ADS, "earn_prog": r["earn_prog"], "earn_per_dg": EARN_ADS_PER_DG,
        "wheel_ads": r["wheel_ads"], "wheel_need": WHEEL_ADS, "wheel_done": bool(r["wheel_done"]),
        "case_ads": r["case_ads"], "case_need": CASE_ADS, "case_done": bool(r["case_done"]),
        "gc_pending": r["gc_pending"], "rate_milli": DG_TO_MILLI,
        "wheel": [{"id": p["id"], "title": p["title"], "chance": p["chance"]} for p in WHEEL],
        "case": [{"id": p["id"], "title": p["title"], "chance": p["chance"]} for p in CASE],
    }


def state(tg):
    tg = _tg_id(tg)
    if not tg: return "bad", {}
    with _lock:
        return "ok", _view(_load(tg))


def ad_start(tg, purpose):
    tg = _tg_id(tg)
    if not tg or purpose not in _PURPOSES: return "bad", {}
    with _lock:
        r = _load(tg)
        if purpose == "earn" and r["ads_earn"] >= EARN_DAILY_ADS: return "limit", _view(r)
        if purpose == "wheel" and (r["wheel_done"] or r["wheel_ads"] >= WHEEL_ADS): return "limit", _view(r)
        if purpose == "case" and (r["case_done"] or r["case_ads"] >= CASE_ADS): return "limit", _view(r)
        _save(tg, ad_for=purpose, ad_at=datetime.now(timezone.utc).isoformat())
        return "ok", _view(r)


def ad_done(tg):
    """Игрок досмотрел ролик. Засчитываем для того, для чего начали, если прошло не меньше MIN_AD_SEC."""
    tg = _tg_id(tg)
    if not tg: return "bad", {}
    with _lock:
        r = _load(tg)
        purpose, at = r.get("ad_for"), r.get("ad_at")
        if purpose not in _PURPOSES or not at: return "no_start", _view(r)
        try: waited = (datetime.now(timezone.utc) - datetime.fromisoformat(str(at).replace("Z", "+00:00"))).total_seconds()
        except ValueError: waited = 0
        if waited < MIN_AD_SEC: return "too_fast", _view(r)
        upd = {"ad_for": None, "ad_at": None}
        gained = 0
        if waited > AD_MAX_SEC: return _after(tg, upd, r, 0)
        if purpose == "earn":
            if r["ads_earn"] >= EARN_DAILY_ADS: return "limit", _view(r)
            upd["ads_earn"] = r["ads_earn"] + 1
            prog = r["earn_prog"] + 1
            if prog >= EARN_ADS_PER_DG:
                prog, gained = 0, 1
                upd["dg"] = r["dg"] + 1
            upd["earn_prog"] = prog
        elif purpose == "wheel":
            if r["wheel_done"] or r["wheel_ads"] >= WHEEL_ADS: return "limit", _view(r)
            upd["wheel_ads"] = r["wheel_ads"] + 1
        else:
            if r["case_done"] or r["case_ads"] >= CASE_ADS: return "limit", _view(r)
            upd["case_ads"] = r["case_ads"] + 1
        return _after(tg, upd, r, gained)


def _after(tg, upd, r, gained):
    _save(tg, **upd)
    r.update(upd)
    if gained: _log(tg, "earn", f"+{gained} DG")
    v = _view(r)
    v["gained"] = gained
    return "ok", v


def _roll(table):
    n = secrets.randbelow(100)
    acc = 0
    for i, p in enumerate(table):
        acc += p["chance"]
        if n < acc: return i, p
    return len(table) - 1, table[-1]


def _play(tg, kind):
    table, done_key, ads_key, need = (WHEEL, "wheel_done", "wheel_ads", WHEEL_ADS) if kind == "wheel" else (CASE, "case_done", "case_ads", CASE_ADS)
    tg = _tg_id(tg)
    if not tg: return "bad", {}
    with _lock:
        r = _load(tg)
        if r[done_key]: return "done", _view(r)
        if r[ads_key] < need: return "need_ads", _view(r)
        idx, p = _roll(table)
        upd = {done_key: True, ads_key: 0}
        if p["dg"]: upd["dg"] = r["dg"] + p["dg"]
        if p["gc"]: upd["gc_pending"] = r["gc_pending"] + p["gc"]
        _save(tg, **upd)                     # сначала отмечаем «сыграно», потом выдаём кристаллы бота
        if p["milli"]:
            try: supabase.rpc("tgbot_add", {"p_tg": tg, "p_amount": p["milli"]}).execute()
            except Exception as e:
                print("[dg] кристаллы бота не выданы, откат:", e)
                _save(tg, **{done_key: False, ads_key: need, "dg": r["dg"], "gc_pending": r["gc_pending"]})
                return "fail", _view(r)
        r.update(upd)
        _log(tg, kind, p["id"])
        v = _view(r)
        v["prize"] = {"id": p["id"], "index": idx, "title": p["title"], "dg": p["dg"], "milli": p["milli"], "gc": p["gc"]}
        return "ok", v


def spin(tg): return _play(tg, "wheel")
def open_case(tg): return _play(tg, "case")


def gc_claim(tg):
    """Игра забирает игровые кристаллы-приз (один раз: после выдачи счётчик обнуляется)."""
    tg = _tg_id(tg)
    if not tg: return "bad", {}
    with _lock:
        r = _load(tg)
        n = r["gc_pending"]
        if n > 0: _save(tg, gc_pending=0)
        r["gc_pending"] = 0
        v = _view(r)
        v["gc"] = n
        return "ok", v


def exchange(tg, amount):
    """Обмен DG на кристаллы бота: 1 DG = 0,025 кристалла. DG списываем до зачисления, при сбое возвращаем."""
    tg = _tg_id(tg)
    if not tg or not isinstance(amount, int) or isinstance(amount, bool) or not 1 <= amount <= MAX_EXCHANGE: return "bad", {}
    with _lock:
        r = _load(tg)
        if r["dg"] < amount: return "no_dg", _view(r)
        _save(tg, dg=r["dg"] - amount, exchanged=r["exchanged"] + amount)
        try: after = supabase.rpc("tgbot_add", {"p_tg": tg, "p_amount": amount * DG_TO_MILLI}).execute().data
        except Exception as e:
            print("[dg] обмен не прошёл, возврат DG:", e)
            _save(tg, dg=r["dg"], exchanged=r["exchanged"])
            return "fail", _view(r)
        r["dg"] -= amount
        r["exchanged"] += amount
        _log(tg, "exchange", f"{amount} DG -> {amount * DG_TO_MILLI} тысячных")
        v = _view(r)
        got = amount * DG_TO_MILLI
        v["crystals_milli"] = got
        if isinstance(after, int) and not isinstance(after, bool) and after >= got:
            _notify(tg, "💎 Обмен DG на кристаллы\n\n"
                        f"С баланса Arrow Puzzle списано: {amount} DG\n"
                        f"Курс: 1 DG = {_milli_text(DG_TO_MILLI)} кристалла\n"
                        f"Зачислено: +{_milli_text(got)} 💎\n\n"
                        f"Было: {_milli_text(after - got)} 💎\n"
                        f"Стало: {_milli_text(after)} 💎")
        return "ok", v
