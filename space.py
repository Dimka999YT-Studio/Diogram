"""Diogram Space Station (версия 0.1): лобби и свободная ходьба по карте «Офисная станция».

Всё хранится в памяти процесса (как «печатает…», лобби игры в прятки и командная Dio Game): сервис работает одним
процессом gunicorn. Сервер авторитетен: клиент шлёт только направление движения (dx, dy), позиции считает сервер
по тем же правилам коллизий, что описаны в карте (MAP отдаётся клиенту, чтобы он предсказывал свой ход).
Версия 0.2: роли (Сотрудник, Саботажник), убийства, тела, репорт и кнопка «СБОР», собрание (обсуждение с чатом и голосование),
призраки, победа. Версия 0.3: 12 заданий (по 5 на игрока), общая шкала заданий экипажа (победа при 100%).
Версия 0.5: саботаж (двери, реактор, свет, связь) и вентиляция. Остальных ролей пока нет.
Аккаунт @Diogramchik (id 1000028) это бот-анонсёр, как @Games у Dio Game.
"""
import math
import secrets
import threading
import time

BOT_ID = 1000028
INVITE_TEXT = ("🚀 Diogram Space Station\n\nСтанция, экипаж и предатели среди своих. Собери друзей в комнате "
               "(код из 5 букв) или найди открытую комнату в списке. Найди саботажников и проголосуй, пока они не убрали всех.")

W, H = 1880, 1180
PLAYER_R = 14
SPEED = 170.0            # пикселей в секунду
MAX_DT = 1.0             # дольше этого за один запрос мир не досчитывается; на слабой связи запросы идут реже 0,3 с, и меньший предел отставлял сервер от клиента (телепорт назад)
VIS_R = 380.0            # игрок видит других только в этом радиусе (сервер не отдаёт дальше)
MIN_PLAYERS = 4
MAX_PLAYERS = 10
IDLE_KICK = 25           # нет запросов дольше этого (сек): игрок вышел
LOBBY_TTL = 7200         # лобби живёт не дольше двух часов
MAX_LOBBIES = 150
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ"   # без O и I: их путают с нулём и единицей
CODE_LEN = 5
TONES = 6                # оттенков кожи (бесплатно у всех)
TIES = 12                # цветов галстука; в комнате у каждого свой
KILL_DIST = 46.0         # около 1,5 шага
KILL_CD = 25.0           # перезарядка убийства
START_PAUSE = 10.0       # после старта и после собрания убивать нельзя
REPORT_DIST = 64.0
BUTTON_DIST = 100.0
BUTTON_POS = (940.0, 600.0)
MEETINGS = 1             # вызовов кнопки на игрока за матч
DISCUSS = 45.0           # обсуждение (чат)
VOTE = 30.0              # голосование
RESULT = 7.0             # показ итога голосования
CHAT_MAX = 100
CHAT_KEEP = 60
TASKS_PER = 5            # заданий на игрока
TASK_DIST = 78.0         # рядом со станцией задания
TASK_SLACK = 1.6         # при сдаче допуск на расстояние шире (на случай небольшого дрейфа)
SAB_CD = 25.0            # пауза между саботажами (после предыдущего или после починки)
SAB_FIRST = 20.0         # первый саботаж не раньше, чем через столько секунд после старта
DOOR_SEC = 10.0          # двери закрыты столько секунд
REACTOR_SEC = 40.0       # до взрыва реактора (победа саботажников)
REACTOR_HOLD = 8.0       # панель реактора держится столько секунд после нажатия; нужны обе одновременно
LIGHTS_VIS = 120.0       # обзор сотрудников при выключенном свете
FIX_DIST = 70.0          # рядом с панелью починки
VENT_DIST = 56.0         # рядом с люком
POP_SEC = 1.3            # столько секунд люк «выдаёт» вышедшего или вошедшего
SHIELD_DIST = 64.0        # Медик: щит ставится на игрока в этом радиусе
SHOOT_DIST = 90.0         # Охранник: выстрел по ближайшему в этом радиусе
ENG_FIX_DIST = 210.0      # Инженер чинит панели издалека
ENG_HOLD = 3.0            # и панель реактора у него держится быстрее
SPY_VIS = 520.0           # у Шпиона обзор шире
SPY_LIGHTS_VIS = 170.0
CREW_SUBS = ("medic", "engineer", "survivor", "spy", "saboteur", "general")      # особые мирные
NEUTRAL_SUBS = ("jester", "guard", "loner", "warden")                        # нейтральные
SUB_NAMES = {"medic": "Медик", "engineer": "Инженер", "survivor": "Выживший", "spy": "Шпион", "jester": "Шут", "guard": "Охранник",
             "saboteur": "Диверсант", "general": "Генерал", "loner": "Одиночка", "warden": "Смотритель"}
AB_DIST = {"medic": SHIELD_DIST, "guard": SHOOT_DIST, "saboteur": SHIELD_DIST, "general": SHIELD_DIST}   # радиус способности по кнопке
GENERAL_ROLES = ("medic", "engineer", "survivor", "spy")      # в какие роли Генерал может переименовать цель
STAFF_TEST_ROLES = ("owner", "developer")   # владелец и разработчик могут запустить тестовую игру без набора игроков

# ---------------- карта «Офисная станция» ----------------
COLS = (80, 700, 1320)
ROWS = (80, 460, 840)
RW, RH = 480, 260
_NAMES = (("Кабинет директора", "Кафетерий", "Медблок"),
          ("Охрана", "Центральный офис", "Архив"),
          ("Инженерная", "Серверная", "Реактор"))
_IDS = (("director", "cafeteria", "medbay"), ("security", "central", "archive"), ("engineering", "server", "reactor"))
ROOMS = [{"id": _IDS[r][c], "name": _NAMES[r][c], "x": COLS[c], "y": ROWS[r], "w": RW, "h": RH}
         for r in range(3) for c in range(3)]
CORRIDORS = []
for _c in COLS:                      # вертикальные проходы между рядами комнат
    for _r in range(2):
        CORRIDORS.append((_c + RW // 2 - 50, ROWS[_r] + RH, 100, ROWS[_r + 1] - (ROWS[_r] + RH)))
for _r in ROWS:                      # горизонтальные проходы между колоннами
    for _c in range(2):
        CORRIDORS.append((COLS[_c] + RW, _r + RH // 2 - 50, COLS[_c + 1] - (COLS[_c] + RW), 100))
# непроходимая мебель: x, y, w, h, вид (для рисования на клиенте)
SOLIDS = [
    (140, 130, 160, 60, "desk"),
    (780, 150, 110, 60, "table"), (960, 150, 110, 60, "table"), (870, 250, 110, 60, "table"),
    (1400, 140, 70, 110, "bed"), (1500, 140, 70, 110, "bed"),
    (120, 520, 200, 50, "console"),
    (900, 560, 80, 80, "button"),
    (1360, 520, 380, 36, "shelf"), (1360, 620, 380, 36, "shelf"),
    (140, 900, 120, 120, "machine"),
    (740, 880, 60, 160, "rack"), (860, 880, 60, 160, "rack"), (980, 880, 60, 160, "rack"),
    (1500, 920, 120, 120, "core"),
]
SPAWN = (940, 600)
# станции заданий: вид -> (x, y, комната, минимальное время решения в секундах)
STATIONS = {
    "wiring":     (420, 900, "engineering", 3.0),
    "access":     (430, 520, "security", 2.0),
    "reactor":    (1400, 1050, "reactor", 4.0),
    "lab":        (1700, 200, "medbay", 3.0),
    "nav":        (480, 200, "director", 2.0),
    "data":       (1100, 900, "server", 7.0),
    "filters":    (740, 300, "cafeteria", 3.0),
    "cargo":      (1560, 690, "archive", 3.0),
    "antenna":    (1700, 900, "reactor", 3.0),
    "engine":     (400, 1060, "engineering", 2.0),
    "monitoring": (200, 660, "security", 2.0),
    "pressure":   (750, 680, "central", 3.0),
}
# панели починки саботажа: ключ -> (x, y, комната)
PANELS = {
    "lights":    (520, 960, "engineering"),
    "comms":     (1100, 1060, "server"),
    "reactor_a": (1360, 900, "reactor"),
    "reactor_b": (1760, 1040, "reactor"),
}
# люки (вентиляция): id -> (x, y, комната, сеть); внутри сети можно перемещаться из любого люка в любой
VENTS = {
    "v1": (520, 300, "director", 0), "v2": (1140, 300, "cafeteria", 0), "v3": (1760, 300, "medbay", 0),
    "v4": (520, 690, "security", 1), "v8": (1140, 500, "central", 1), "v5": (1770, 700, "archive", 1),
    "v6": (120, 1060, "engineering", 2), "v9": (720, 1070, "server", 2), "v7": (1780, 1070, "reactor", 2),
}
# двери: комната -> прямоугольники-перемычки в начале проходов (закрываются саботажем «Двери»)
DOORS = {r["id"]: [] for r in ROOMS}
_DT = 14
for _cx, _cy, _cw, _ch in CORRIDORS:
    for _r in ROOMS:
        if _cw == 100 and _cx == _r["x"] + RW // 2 - 50:                      # вертикальный проход
            if _r["y"] + RH == _cy: DOORS[_r["id"]].append((_cx, _cy, _cw, _DT))
            if _r["y"] == _cy + _ch: DOORS[_r["id"]].append((_cx, _cy + _ch - _DT, _cw, _DT))
        if _ch == 100 and _cy == _r["y"] + RH // 2 - 50:                      # горизонтальный проход
            if _r["x"] + RW == _cx: DOORS[_r["id"]].append((_cx, _cy, _DT, _ch))
            if _r["x"] == _cx + _cw: DOORS[_r["id"]].append((_cx + _cw - _DT, _cy, _DT, _ch))
_WALK = [(r["x"], r["y"], r["w"], r["h"]) for r in ROOMS] + list(CORRIDORS)

MAP = {
    "w": W, "h": H, "r": PLAYER_R, "speed": SPEED, "vis": VIS_R, "spawn": list(SPAWN),
    "rooms": ROOMS, "corridors": [list(c) for c in CORRIDORS],
    "solids": [list(s) for s in SOLIDS],
    "stations": [{"kind": k, "x": v[0], "y": v[1], "room": v[2]} for k, v in STATIONS.items()], "task_dist": TASK_DIST,
    "panels": {k: [v[0], v[1], v[2]] for k, v in PANELS.items()}, "vents": [{"id": k, "x": v[0], "y": v[1], "room": v[2], "net": v[3]} for k, v in VENTS.items()],
    "doors": {k: [list(x) for x in v] for k, v in DOORS.items()}, "fix_dist": FIX_DIST, "vent_dist": VENT_DIST, "lights_vis": LIGHTS_VIS,
    "button": list(BUTTON_POS), "kill_dist": KILL_DIST, "report_dist": REPORT_DIST, "button_dist": BUTTON_DIST,
}


def _in_walk(x, y):
    for rx, ry, rw, rh in _WALK:
        if rx <= x <= rx + rw and ry <= y <= ry + rh: return True
    return False


def free(x, y, doors=()):
    """Можно ли стоять кружком PLAYER_R в точке (x, y): центр и четыре края внутри комнат/проходов, мебель не задета."""
    r = PLAYER_R
    for px, py in ((x, y), (x - r, y), (x + r, y), (x, y - r), (x, y + r)):
        if not _in_walk(px, py): return False
    for sx, sy, sw, sh, _k in SOLIDS:
        nx = min(max(x, sx), sx + sw); ny = min(max(y, sy), sy + sh)
        if (x - nx) ** 2 + (y - ny) ** 2 < r * r: return False
    for sx, sy, sw, sh in doors:
        nx = min(max(x, sx), sx + sw); ny = min(max(y, sy), sy + sh)
        if (x - nx) ** 2 + (y - ny) ** 2 < r * r: return False
    return True


def step(x, y, dx, dy, dt, doors=()):
    """Сдвиг на dt секунд в направлении (dx, dy); по осям отдельно, чтобы скользить вдоль стен."""
    ln = math.hypot(dx, dy)
    if ln < 1e-6: return x, y
    if ln > 1.0: dx, dy = dx / ln, dy / ln
    dt = min(max(dt, 0.0), MAX_DT)
    nx, ny = x + dx * SPEED * dt, y + dy * SPEED * dt
    if free(nx, ny, doors): return nx, ny
    if free(nx, y, doors): return nx, y
    if free(x, ny, doors): return x, ny
    return x, y


# ---------------- лобби ----------------
class Player:
    __slots__ = ("uid", "name", "tone", "tie", "x", "y", "face", "mv", "last", "last_move", "role", "alive", "ejected",
                 "kill_at", "meetings", "voted", "tasks", "cur", "vent", "pop", "sub", "used", "shield", "kills", "warden", "note", "cos", "lock")

    def __init__(self, uid, name, tie):
        self.uid = uid; self.name = name; self.tone = 0; self.tie = tie
        self.x, self.y = SPAWN; self.face = 1; self.mv = False
        self.last = time.time(); self.last_move = self.last; self.lock = 0.0   # lock: до этого времени позицию от клиента не берём (сервер сам переставил)
        self.role = None; self.alive = True; self.ejected = False; self.kill_at = 0.0; self.meetings = MEETINGS; self.voted = None
        self.vent = None; self.pop = 0.0         # люк: id люка, где сидит саботажник; pop: до какого времени его выдаёт вспышка
        self.tasks = []; self.cur = None      # tasks: [{kind, done}], cur: {kind, secret, t0} (открытое задание)
        self.cos = {}; self.kills = [0, 0]; self.warden = False; self.note = None   # kills: убито [предателей, мирных] (Одиночка); warden: копирует роли; note: разовое сообщение о смене роли
        self.sub = None; self.used = False; self.shield = False   # особая роль, способность потрачена, щит (Медик / Выживший)


def _new_sab():
    return {"cd": 0.0, "doors": {}, "act": None}      # act: {kind, t0, until|None, fix:{a,b}} для reactor/lights/comms


class Lobby:
    def __init__(self, code, host, public):
        self.code = code; self.host = host; self.public = public
        self.state = "lobby"      # lobby | playing | meeting | ended
        self.players = {}         # uid -> Player, порядок вставки = порядок входа
        self.created = time.time()
        self.test = False         # владелец запустил тестовую игру (без набора игроков)
        self.free = False         # меньше 4 игроков: победа не проверяется, можно спокойно проверять механику
        self.started = 0.0
        self.bodies = []          # [{id, uid, x, y, tone, tie}]
        self.body_seq = 0
        self.meeting = None
        self.chat = []
        self.chat_seq = 0
        self.winner = None
        self.reason = None; self.jester = None
        self.t_start = 0.0; self.settled = False; self.pay = {}     # награда за матч: выдаётся один раз после конца игры
        self.sab = _new_sab()

    def free_tie(self):
        used = {p.tie for p in self.players.values()}
        for t in range(TIES):
            if t not in used: return t
        return 0


_LOCK = threading.RLock()
_LOBBIES = {}
_USER = {}                        # uid -> code


def _drop(uid):
    code = _USER.pop(uid, None)
    lb = _LOBBIES.get(code) if code else None
    if not lb: return
    lb.players.pop(uid, None)
    if not lb.players:
        _LOBBIES.pop(code, None)
        return
    if lb.host == uid: lb.host = next(iter(lb.players))      # права получает самый давний игрок
    if lb.state in ("playing", "meeting"): _check_win(lb)


def _reap(now):
    for code in list(_LOBBIES):
        lb = _LOBBIES.get(code)
        if not lb: continue
        for uid in [u for u, p in lb.players.items() if now - p.last > IDLE_KICK]:
            _drop(uid)
        lb = _LOBBIES.get(code)
        if lb and now - lb.created > LOBBY_TTL:
            for uid in list(lb.players): _drop(uid)


def _clean_name(name):
    n = " ".join(str(name or "").split())[:20]
    return n or "Игрок"


def _new_code():
    for _ in range(200):
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LEN))
        if code not in _LOBBIES: return code
    return None


def normalize_code(text):
    return "".join(ch for ch in str(text or "").upper() if ch in CODE_ALPHABET)[:CODE_LEN]


def create(uid, name, public):
    with _LOCK:
        now = time.time(); _reap(now)
        _drop(uid)
        if len(_LOBBIES) >= MAX_LOBBIES: return None, "Сейчас слишком много комнат, попробуй чуть позже"
        code = _new_code()
        if not code: return None, "Не удалось создать комнату, попробуй ещё раз"
        lb = Lobby(code, uid, bool(public)); _LOBBIES[code] = lb
        lb.players[uid] = Player(uid, _clean_name(name), lb.free_tie()); _USER[uid] = code
        return code, None


def join(uid, name, code):
    code = normalize_code(code)
    with _LOCK:
        now = time.time(); _reap(now)
        if len(code) != CODE_LEN: return None, "Код состоит из 5 букв"
        lb = _LOBBIES.get(code)
        if not lb: return None, "Комната не найдена"
        if uid in lb.players:
            lb.players[uid].last = now; return code, None
        if lb.state != "lobby": return None, "Игра уже началась"
        if len(lb.players) >= MAX_PLAYERS: return None, "Комната заполнена"
        _drop(uid)
        lb.players[uid] = Player(uid, _clean_name(name), lb.free_tie()); _USER[uid] = code
        return code, None


def list_public():
    with _LOCK:
        _reap(time.time())
        out = []
        for lb in _LOBBIES.values():
            if lb.public and lb.state == "lobby" and len(lb.players) < MAX_PLAYERS:
                host = lb.players.get(lb.host)
                out.append({"code": lb.code, "host": host.name if host else "", "count": len(lb.players), "max": MAX_PLAYERS})
        out.sort(key=lambda r: -r["count"])
        return out[:50]


def _lobby_of(uid):
    code = _USER.get(uid)
    return _LOBBIES.get(code) if code else None


def leave(uid):
    with _LOCK: _drop(uid)


# ---------------- игровая логика ----------------
def traitor_count(n):
    if n < 2: return 0
    if n < 6: return 1
    if n < 9: return 2
    return 3


def _ring(lb):
    """Игроки встают кольцом вокруг кнопки (старт и конец собрания)."""
    alive = [p for p in lb.players.values()]
    n = max(len(alive), 1)
    for i, p in enumerate(alive):
        a = 2 * math.pi * i / n
        x, y = SPAWN[0] + math.cos(a) * 125, SPAWN[1] + math.sin(a) * 105
        tries = 0
        while not free(x, y) and tries < 30:
            x, y = SPAWN[0] + secrets.randbelow(260) - 130, SPAWN[1] + 130 + secrets.randbelow(60); tries += 1
        p.x, p.y = x, y; p.mv = False; p.lock = time.time() + 1.5


def _counts(lb):
    tr = sum(1 for p in lb.players.values() if p.alive and p.role == "traitor")   # нейтральные не считаются ни там, ни там
    cr = sum(1 for p in lb.players.values() if p.alive and p.role == "crew")
    return tr, cr


def _progress(lb):
    """Шкала заданий экипажа: считаются задания всех сотрудников (в том числе призраков), у саботажников они ненастоящие."""
    dn = tt = 0
    for p in lb.players.values():
        if p.role != "crew": continue
        tt += len(p.tasks); dn += sum(1 for t in p.tasks if t["done"])
    return dn, tt


def _pick(n):
    return secrets.randbelow(n)


def _shuffled(items):
    a = list(items)
    for i in range(len(a) - 1, 0, -1):
        j = _pick(i + 1); a[i], a[j] = a[j], a[i]
    return a


_MON_PAIRS = (("6", "9"), ("O", "0"), ("E", "Е"), ("М", "N"), ("Б", "Ь"), ("W", "M"), ("Z", "2"), ("S", "5"))


def _gen(kind):
    """Новая загадка: (public для клиента, secret для проверки)."""
    if kind == "wiring":
        right = _shuffled(range(4)); return {"right": right}, right
    if kind == "access":
        code = "".join(str(_pick(10)) for _ in range(4)); return {"code": code}, code
    if kind == "reactor":
        seq = [_pick(9) for _ in range(5)]; return {"seq": seq}, seq
    if kind == "lab":
        t = [_pick(10) for _ in range(3)]; return {"target": t}, t
    if kind == "nav":
        a = 15 * (1 + _pick(23)); return {"target": a}, a
    if kind == "data":
        return {"need": 7.0}, None
    if kind == "filters":
        dirt = sorted(_shuffled(range(12))[:5]); return {"dirt": dirt}, dirt
    if kind == "cargo":
        c = [_pick(3) for _ in range(6)]; return {"crates": c}, c
    if kind == "antenna":
        t = [_pick(11), _pick(11)]; return {"target": t}, t
    if kind == "engine":
        pat = [_pick(2) == 1 for _ in range(5)]
        if not any(pat): pat[_pick(5)] = True
        return {"pattern": pat}, pat
    if kind == "monitoring":
        a, b = _MON_PAIRS[_pick(len(_MON_PAIRS))]
        if _pick(2): a, b = b, a
        odd = _pick(16); grid = [b if i == odd else a for i in range(16)]
        return {"grid": grid}, odd
    if kind == "pressure":
        t = [_pick(4) for _ in range(4)]
        if not any(t): t[_pick(4)] = 1 + _pick(3)
        return {"target": t}, t
    return {}, None


def _same_list(ans, sec, n=None):
    return isinstance(ans, list) and len(ans) == len(sec) and all(
        type(a) in (int, bool) and a == b for a, b in zip(ans, sec))


def _check(kind, sec, ans):
    if kind == "wiring":
        return isinstance(ans, list) and len(ans) == 4 and all(type(a) is int and 0 <= a < 4 for a in ans) \
            and sorted(ans) == [0, 1, 2, 3] and all(sec[ans[i]] == i for i in range(4))
    if kind == "access": return isinstance(ans, str) and ans == sec
    if kind == "nav": return type(ans) is int and ans == sec
    if kind == "data": return True
    if kind == "monitoring": return type(ans) is int and ans == sec
    if kind == "filters": return isinstance(ans, list) and sorted(set(a for a in ans if type(a) is int)) == sec
    if kind in ("reactor", "lab", "cargo", "antenna", "pressure"): return _same_list(ans, sec)
    if kind == "engine":
        return isinstance(ans, list) and len(ans) == 5 and all(type(a) is bool and a == b for a, b in zip(ans, sec))
    return False


def _assign_tasks(lb):
    kinds = list(STATIONS)
    for p in lb.players.values():
        p.tasks = [{"kind": k, "done": False} for k in _shuffled(kinds)[:TASKS_PER]]
        p.cur = None


def task(uid, kind, action, answer=None):
    """Задание: start (открыть, получить загадку), submit (сдать ответ), cancel (закрыть окно).
    Ответ: (вид для игрока + puzzle/ok, ошибка)."""
    with _LOCK:
        now = time.time()
        lb = _lobby_of(uid)
        if not lb or uid not in lb.players: return None, "Ты не в комнате"
        _advance(lb, now)
        p = lb.players[uid]; p.last = now
        if lb.state != "playing": return _view(lb, uid, now), None
        if action == "cancel":
            p.cur = None
            return _view(lb, uid, now), None
        if p.role == "traitor": return None, "У саботажников нет заданий"
        if action == "start" and p.vent: return None, "Сначала выйди из люка"
        if action == "start" and lb.sab["act"] and lb.sab["act"]["kind"] == "comms" and p.role != "traitor": return None, "Связь потеряна: задания недоступны"
        t = next((x for x in p.tasks if x["kind"] == kind), None)
        if not t or kind not in STATIONS: return None, "Такого задания у тебя нет"
        if t["done"]: return None, "Задание уже выполнено"
        sx, sy, _room, min_sec = STATIONS[kind]
        d2 = _dist2(p.x, p.y, sx, sy)
        if action == "start":
            if d2 > TASK_DIST ** 2: return None, "Подойди к станции задания"
            pub, sec = _gen(kind)
            p.cur = {"kind": kind, "secret": sec, "t0": now}
            v = _view(lb, uid, now); v["puzzle"] = pub; v["task"] = kind
            return v, None
        if action == "submit":
            c = p.cur
            if not c or c["kind"] != kind: return None, "Сначала открой задание"
            if d2 > (TASK_DIST * TASK_SLACK) ** 2: return None, "Ты ушёл от станции"
            if kind == "data": min_sec = 7.0
            if now - c["t0"] < min_sec: return None, "Слишком быстро"
            if not _check(kind, c["secret"], answer):
                p.cur = None
                return None, "Неверно, попробуй ещё раз"
            p.cur = None; t["done"] = True
            _check_win(lb)
            v = _view(lb, uid, now); v["task_ok"] = kind
            return v, None
        return None, "Неизвестное действие"


def _check_win(lb):
    if lb.free or lb.state not in ("playing", "meeting"): return
    tr, cr = _counts(lb)
    dn, tt = _progress(lb)
    for p in lb.players.values():                              # Одиночка: убил всех предателей (мирных не трогал) или всех мирных (предателей не трогал)
        if p.sub != "loner" or not p.alive: continue
        if (p.kills[0] > 0 and p.kills[1] == 0 and tr == 0) or (p.kills[1] > 0 and p.kills[0] == 0 and cr == 0):
            lb.winner = "loner"; lb.state = "ended"; lb.meeting = None
            return
    if tr == 0 or (tt > 0 and dn >= tt): lb.winner = "crew"
    elif tr >= cr + sum(1 for p in lb.players.values() if p.alive and p.sub == "loner"): lb.winner = "traitors"   # живой Одиночка в счёте мирных, иначе путь «убить всех мирных» недостижим
    else: return
    lb.state = "ended"; lb.meeting = None


def _start_meeting(lb, now, caller, reason, dead=None):
    lb.state = "meeting"; lb.bodies = []; lb.chat = []
    for q in lb.players.values(): q.cur = None
    _sab_clear(lb); lb.sab["cd"] = now + SAB_CD; _vent_clear(lb)
    for p in lb.players.values(): p.voted = None; p.mv = False
    lb.meeting = {"stage": "discuss", "stage_t": now, "reason": reason, "caller": caller.uid, "caller_name": caller.name,
                  "dead": dead, "ejected": None, "tally": {}}


def _resolve(lb, now):
    m = lb.meeting
    votes = {}
    skips = 0
    for p in lb.players.values():
        if not p.alive: continue
        v = p.voted
        if v is None or v == 0 or v not in lb.players or not lb.players[v].alive: skips += 1
        else: votes[v] = votes.get(v, 0) + 1
    m["tally"] = dict(votes); m["skips"] = skips
    top = max(votes.values()) if votes else 0
    leaders = [u for u, c in votes.items() if c == top]
    if top > 0 and len(leaders) == 1 and top > skips:
        victim = lb.players[leaders[0]]
        victim.alive = False; victim.ejected = True
        m["ejected"] = victim.uid
        if victim.sub == "jester": lb.jester = victim.uid
        _ghost(lb, victim, now)
    m["stage"] = "result"; m["stage_t"] = now


def _end_meeting(lb, now):
    lb.meeting = None; lb.state = "playing"; lb.started = now
    if lb.jester and not lb.free:                              # Шута изгнали голосованием: он побеждает
        lb.winner = "jester"; lb.state = "ended"
        return
    _ring(lb)
    for p in lb.players.values(): p.kill_at = now + KILL_CD; p.last_move = now
    _check_win(lb)


def _closed_doors(lb, now):
    """Прямоугольники закрытых сейчас дверей (для коллизий и клиента)."""
    out = []
    for room, until in lb.sab["doors"].items():
        if until > now: out.extend(DOORS.get(room, ()))
    return out


def _sab_clear(lb):
    lb.sab["doors"] = {}; lb.sab["act"] = None


def _vent_clear(lb):
    for q in lb.players.values(): q.vent = None; q.pop = 0.0


def _critical(lb):
    return lb.sab["act"]


def _advance_play(lb, now):
    """Таймеры саботажа во время игры: двери, взрыв реактора."""
    sb = lb.sab
    for room in [r for r, u in sb["doors"].items() if u <= now]: del sb["doors"][room]
    a = sb["act"]
    if a and a["kind"] == "reactor" and now >= a["until"]:
        if lb.free:                                   # тестовая игра: победа не проверяется, реактор просто остывает
            sb["act"] = None; sb["cd"] = now + SAB_CD
        else:
            lb.state = "ended"; lb.winner = "traitors"; lb.reason = "reactor"; sb["act"] = None; _vent_clear(lb)


def _advance(lb, now):
    if lb.state == "playing": _advance_play(lb, now); return
    if lb.state != "meeting" or not lb.meeting: return
    m = lb.meeting
    if m["stage"] == "discuss" and now - m["stage_t"] >= DISCUSS:
        m["stage"] = "vote"; m["stage_t"] = now
    if m["stage"] == "vote":
        alive = [p for p in lb.players.values() if p.alive]
        if now - m["stage_t"] >= VOTE or all(p.voted is not None for p in alive): _resolve(lb, now)
    if m["stage"] == "result" and now - m["stage_t"] >= RESULT: _end_meeting(lb, now)


REWARD_ROLL = None     # server.py подставляет space_shop.roll_reward: () -> (галстуки, единицы); пока None, наград нет
MIN_MATCH_SEC = 45
_PAYOUTS = []          # [(uid, галстуки, единицы)]: ждут начисления сервером (pop_payouts)


def _settle(lb, now):
    """Один раз после конца настоящей игры (не тестовой, не короче MIN_MATCH_SEC): каждому оставшемуся игроку случайная награда."""
    if lb.settled: return
    lb.settled = True
    if lb.free or not REWARD_ROLL or now - lb.t_start < MIN_MATCH_SEC: return
    for uid in lb.players:
        ties, units = REWARD_ROLL()
        lb.pay[uid] = (ties, units); _PAYOUTS.append((uid, ties, units))


def pop_payouts():
    with _LOCK:
        out = list(_PAYOUTS); _PAYOUTS.clear(); return out


def set_cos(uid, cos):
    """Надетое игроком (уже проверено магазином): видят все в комнате."""
    with _LOCK:
        lb = _lobby_of(uid)
        if not lb or uid not in lb.players: return False
        lb.players[uid].cos = dict(cos or {})
        return True


def _roster(lb, viewer=None):
    ended = lb.state == "ended"
    out = []
    for p in lb.players.values():
        d = {"id": p.uid, "name": p.name, "tone": p.tone, "tie": p.tie, "host": p.uid == lb.host, "alive": p.alive, "ej": p.ejected}
        if p.cos: d["cos"] = p.cos
        if ended or (viewer and viewer.role == "traitor" and p.role == "traitor"):
            d["role"] = p.role; d["sub"] = p.sub
        out.append(d)
    return out


def _dist2(ax, ay, bx, by): return (ax - bx) ** 2 + (ay - by) ** 2


def _near_body(lb, p):
    best = None
    for b in lb.bodies:
        d = _dist2(p.x, p.y, b["x"], b["y"])
        if d <= REPORT_DIST ** 2 and (best is None or d < best[0]): best = (d, b)
    return best[1] if best else None


def _nearest(lb, p, dist, skip_traitors=False):
    """Ближайший живой игрок (не в люке) в радиусе dist."""
    best = None
    for o in lb.players.values():
        if o.uid == p.uid or not o.alive or o.vent: continue
        if skip_traitors and o.role == "traitor": continue
        d = _dist2(p.x, p.y, o.x, o.y)
        if d <= dist ** 2 and (best is None or d < best[0]): best = (d, o)
    return best[1] if best else None


def _make_body(lb, t):
    lb.body_seq += 1
    lb.bodies.append({"id": lb.body_seq, "uid": t.uid, "x": round(t.x, 1), "y": round(t.y, 1), "tone": t.tone, "tie": t.tie})


def _kill_target(lb, p):
    best = None
    for o in lb.players.values():
        if o.uid == p.uid or not o.alive or o.role == "traitor" or o.vent: continue
        d = _dist2(p.x, p.y, o.x, o.y)
        if d <= KILL_DIST ** 2 and (best is None or d < best[0]): best = (d, o)
    return best[1] if best else None


def _view(lb, uid, now):
    me = lb.players[uid]
    st = {"in_lobby": True, "code": lb.code, "state": lb.state, "public": lb.public, "host": lb.host == uid,
          "me": uid, "min": 1 if lb.test else MIN_PLAYERS, "max": MAX_PLAYERS, "players": _roster(lb, me)}
    if lb.state == "lobby": return st
    st["role"] = me.role; st["sub"] = me.sub; st["alive"] = me.alive
    if lb.state == "ended":
        _settle(lb, now)
        if uid in lb.pay: st["reward"] = lb.pay[uid][0]
        st["winner"] = lb.winner; st["free"] = lb.free; st["reason"] = lb.reason
        dn, tt = _progress(lb); st["progress"] = {"done": dn, "total": tt}; st["by_tasks"] = tt > 0 and dn >= tt
        return st
    if lb.state == "meeting":
        m = lb.meeting
        left = {"discuss": DISCUSS, "vote": VOTE, "result": RESULT}[m["stage"]] - (now - m["stage_t"])
        st["meeting"] = {"stage": m["stage"], "left": max(0, round(left, 1)), "reason": m["reason"], "caller": m["caller_name"],
                         "dead": m["dead"], "voted": [p.uid for p in lb.players.values() if p.voted is not None],
                         "my_vote": me.voted}
        if m["stage"] == "result":
            st["meeting"]["ejected"] = m["ejected"]; st["meeting"]["tally"] = m["tally"]; st["meeting"]["skips"] = m.get("skips", 0)
        st["chat"] = lb.chat[-CHAT_KEEP:]
        dn, tt = _progress(lb); st["progress"] = {"done": dn, "total": tt}
        return st
    # playing
    sb = lb.sab; a = sb["act"]
    comms = bool(a and a["kind"] == "comms")
    hide_tasks = comms and me.role != "traitor"                   # без связи у сотрудников пропадают список и шкала заданий
    dn, tt = _progress(lb)
    st["progress"] = None if hide_tasks else {"done": dn, "total": tt}
    st["tasks"] = [] if (hide_tasks or me.role == "traitor") else [dict(t) for t in me.tasks]   # у саботажников заданий нет
    st["comms"] = comms
    st["x"], st["y"] = round(me.x, 1), round(me.y, 1)
    ghost = not me.alive
    dark = bool(a and a["kind"] == "lights" and me.alive and me.role != "traitor")
    vis = (SPY_LIGHTS_VIS if me.sub == "spy" else LIGHTS_VIS) if dark else (SPY_VIS if me.sub == "spy" and me.alive else VIS_R)
    st["vis"] = vis
    others = []
    for p in lb.players.values():
        if p.uid == uid: continue
        if not ghost and not p.alive: continue                 # живые не видят призраков
        popping = p.pop > now
        if p.vent and not popping and not (me.role == "traitor" and me.alive) and not ghost: continue   # сидящий в люке невидим
        if ghost or _dist2(p.x, p.y, me.x, me.y) <= vis * vis:
            d = {"id": p.uid, "x": round(p.x, 1), "y": round(p.y, 1), "f": p.face, "mv": p.mv, "g": not p.alive}
            if popping: d["pop"] = True
            if p.vent: d["vent"] = True
            others.append(d)
    st["others"] = others
    st["bodies"] = [dict(b) for b in lb.bodies if ghost or _dist2(b["x"], b["y"], me.x, me.y) <= vis * vis]
    st["doors"] = [list(r) for r in _closed_doors(lb, now)]
    st["door_rooms"] = [r for r, u in sb["doors"].items() if u > now]
    if a:
        st["sab"] = {"kind": a["kind"], "left": round(max(0.0, a["until"] - now), 1) if a["until"] else None,
                     "fix": {k: v > now for k, v in a["fix"].items()}}
    else:
        st["sab"] = None
    if me.alive:
        st["near_fix"] = _fixable(lb, me) is not None
        if me.vent:
            net = VENTS[me.vent][3]
            st["vent"] = {"id": me.vent, "links": [k for k, v in VENTS.items() if v[3] == net and k != me.vent]}
        if me.role == "traitor":
            st["sab_cd"] = round(max(0.0, sb["cd"] - now, lb.started + SAB_FIRST - now), 1)
            st["near_vent"] = (not me.vent) and _near_vent(me) is not None
        if me.sub in AB_DIST:
            st["ab"] = {"used": me.used, "near": _nearest(lb, me, AB_DIST[me.sub]) is not None}
        if me.sub in ("survivor", "medic"): st["shield"] = me.shield
        st["near_body"] = _near_body(lb, me) is not None
        st["near_button"] = me.meetings > 0 and not (a and a["kind"] == "reactor") and _dist2(me.x, me.y, BUTTON_POS[0], BUTTON_POS[1]) <= BUTTON_DIST ** 2
        if _can_kill_role(me):
            st["kill_cd"] = round(max(0.0, me.kill_at - now, lb.started + START_PAUSE - now), 1)
            st["can_kill"] = (_kill_target(lb, me) if me.role == "traitor" else _loner_target(lb, me)) is not None
        if me.sub == "loner": st["lk"] = list(me.kills)
        if me.note: st["note"] = me.note; me.note = None
    return st


def _full_view(uid):
    lb = _lobby_of(uid)
    return _view(lb, uid, time.time()) if lb and uid in lb.players else None


def state(uid):
    """Состояние лобби игрока (опрос ожидания). Без лобби: None."""
    with _LOCK:
        now = time.time(); _reap(now)
        lb = _lobby_of(uid)
        if not lb or uid not in lb.players: return None
        lb.players[uid].last = now
        _advance(lb, now)
        return _view(lb, uid, now)


def set_look(uid, tone, tie):
    with _LOCK:
        lb = _lobby_of(uid)
        if not lb or lb.state != "lobby": return None, "Менять облик можно только в лобби"
        p = lb.players[uid]
        if tone is not None:
            if not 0 <= tone < TONES: return None, "Такого оттенка нет"
            p.tone = tone
        if tie is not None:
            if not 0 <= tie < TIES: return None, "Такого цвета нет"
            if any(o.tie == tie and o.uid != uid for o in lb.players.values()): return None, "Этот цвет уже занят"
            p.tie = tie
        p.last = time.time()
        return _view(lb, uid, p.last), None


def set_public(uid, public):
    with _LOCK:
        lb = _lobby_of(uid)
        if not lb: return None, "Ты не в комнате"
        if lb.host != uid: return None, "Это может только хост"
        lb.public = bool(public)
        return _view(lb, uid, time.time()), None


def _loner_target(lb, p):
    """Одиночка бьёт ближайшего живого игрока любой роли."""
    return _nearest(lb, p, KILL_DIST)


def _can_kill_role(p):
    return p.role == "traitor" or p.sub == "loner"


def _set_role(p, role, sub, note=None):
    """Смена роли игрока (Генерал, Диверсант, Смотритель)."""
    p.role = role; p.sub = sub; p.used = False; p.shield = sub == "survivor"; p.kills = [0, 0]; p.warden = sub == "warden"
    if note: p.note = note


def _ghost(lb, victim, now):
    """Игрок стал духом: живые Смотрители копируют его текущую роль."""
    for w in lb.players.values():
        if not w.warden or not w.alive or w.uid == victim.uid: continue
        _set_role(w, victim.role, victim.sub, "Ты скопировал роль: " + (SUB_NAMES.get(victim.sub) or ("Саботажник" if victim.role == "traitor" else "Сотрудник")))
        w.warden = True; w.kill_at = now + KILL_CD


def start(uid, role, force_sub=None):
    with _LOCK:
        lb = _lobby_of(uid)
        if not lb: return None, "Ты не в комнате"
        if lb.host != uid: return None, "Начать может только хост"
        if lb.state != "lobby": return None, "Игра уже идёт"
        lb.test = role in STAFF_TEST_ROLES
        need = 1 if lb.test else MIN_PLAYERS
        n = len(lb.players)
        if n < need: return None, "Нужно минимум %d игрока(ов)" % need
        now = time.time()
        lb.free = n < 3 or (lb.test and force_sub in SUB_NAMES)   # тестовая игра (1-2 человека или выбранная роль): победа не проверяется; с 3 играющими правила настоящие
        ids = list(lb.players)
        for i in range(len(ids) - 1, 0, -1):                   # перемешиваем честно (secrets)
            j = secrets.randbelow(i + 1); ids[i], ids[j] = ids[j], ids[i]
        tn = traitor_count(n)
        nn = 2 if n >= 10 else (1 if n >= 7 else 0)            # нейтральные
        cs = min(len(CREW_SUBS), max(0, (n - tn - nn) // 2)) if n >= 4 else 0   # особые мирные
        if lb.test and force_sub in SUB_NAMES: cs = nn = 0
        subs_n = _shuffled(NEUTRAL_SUBS)[:nn]
        subs_c = _shuffled(CREW_SUBS)[:cs]
        for k, u in enumerate(ids):
            p = lb.players[u]
            p.role = "traitor" if k < tn else "crew"; p.sub = None
            if p.role == "crew":
                if subs_n: p.sub = subs_n.pop(); p.role = "neutral"
                elif subs_c: p.sub = subs_c.pop()
            p.used = False; p.shield = p.sub == "survivor"
            p.alive = True; p.ejected = False; p.voted = None; p.meetings = MEETINGS; p.kill_at = now + KILL_CD; p.last_move = now
        if lb.test and force_sub in SUB_NAMES:                 # проверка роли (только владелец и разработчик): роль получает хост
            hp = lb.players[uid]
            if hp.role == "traitor":                           # роль предателя уходит другому, чтобы предатели не пропали
                other = next((q for q in lb.players.values() if q.uid != uid), None)
                if other: other.role = "traitor"; other.sub = None; other.shield = False
            hp.sub = force_sub; hp.shield = force_sub == "survivor"
            hp.role = "neutral" if force_sub in NEUTRAL_SUBS else "crew"
        for q in lb.players.values(): q.warden = q.sub == "warden"; q.kills = [0, 0]; q.note = None
        lb.jester = None
        lb.bodies = []; lb.chat = []; lb.meeting = None; lb.winner = None; lb.reason = None; lb.started = now; lb.t_start = now; lb.settled = False; lb.pay = {}; lb.state = "playing"
        lb.sab = _new_sab(); lb.sab["cd"] = now + SAB_FIRST; _vent_clear(lb)
        _assign_tasks(lb)
        _ring(lb)
        return _view(lb, uid, now), None


def stop(uid):
    """Хост возвращает комнату в лобби (в любой момент игры или после итогов)."""
    with _LOCK:
        lb = _lobby_of(uid)
        if not lb: return None, "Ты не в комнате"
        if lb.host != uid: return None, "Это может только хост"
        lb.state = "lobby"; lb.meeting = None; lb.bodies = []; lb.chat = []; lb.winner = None; lb.reason = None; lb.jester = None; lb.settled = False; lb.pay = {}; lb.sab = _new_sab(); _vent_clear(lb)
        for p in lb.players.values(): p.role = None; p.sub = None; p.used = False; p.shield = False; p.warden = False; p.kills = [0, 0]; p.note = None; p.alive = True; p.ejected = False; p.voted = None; p.tasks = []; p.cur = None
        return _view(lb, uid, time.time()), None


def _near_panel(p, key):
    x, y, _r = PANELS[key]
    reach = ENG_FIX_DIST if p.sub == "engineer" else FIX_DIST
    return _dist2(p.x, p.y, x, y) <= reach ** 2


def _near_vent(p):
    best = None
    for vid, (x, y, _room, _net) in VENTS.items():
        d = _dist2(p.x, p.y, x, y)
        if d <= VENT_DIST ** 2 and (best is None or d < best[0]): best = (d, vid)
    return best[1] if best else None


def _fixable(lb, p):
    """Какую панель сейчас можно чинить рядом с игроком (ключ панели) или None."""
    a = lb.sab["act"]
    if not a: return None
    if a["kind"] == "lights": return "lights" if _near_panel(p, "lights") else None
    if a["kind"] == "comms": return "comms" if _near_panel(p, "comms") else None
    if a["kind"] == "reactor":
        for k in ("reactor_a", "reactor_b"):
            if _near_panel(p, k): return k
    return None


def use(uid, act, arg=None):
    """Действия в игре: kill, report, button, sab (саботаж), fix (починка), vent / vent_to / vent_out (люки)."""
    with _LOCK:
        now = time.time()
        lb = _lobby_of(uid)
        if not lb or uid not in lb.players: return None, "Ты не в комнате"
        _advance(lb, now)
        p = lb.players[uid]; p.last = now
        if lb.state != "playing": return _view(lb, uid, now), None
        if not p.alive: return None, "Призраки ничего не могут"
        sb = lb.sab
        if p.vent and act not in ("vent_to", "vent_out"): return None, "Сначала выйди из люка"
        if act == "kill":
            if not _can_kill_role(p): return None, "Ты не саботажник"
            if now < lb.started + START_PAUSE or now < p.kill_at: return None, "Ещё не готово"
            t = _kill_target(lb, p) if p.role == "traitor" else _loner_target(lb, p)
            if not t: return None, "Рядом никого нет"
            if t.shield:
                t.shield = False; p.kill_at = now + KILL_CD
                return None, "Цель под защитой: удар не прошёл"
            t.alive = False
            _make_body(lb, t)
            if p.sub == "loner" and p.role != "traitor":
                if t.role == "traitor": p.kills[0] += 1
                elif t.role == "crew": p.kills[1] += 1
            if free(t.x, t.y, _closed_doors(lb, now)): p.x, p.y = t.x, t.y; p.lock = now + 1.0
            p.kill_at = now + KILL_CD
            _ghost(lb, t, now)
            _check_win(lb)
        elif act == "shield":
            if p.sub != "medic": return None, "Ты не Медик"
            if p.used: return None, "Щит уже использован"
            t = _nearest(lb, p, SHIELD_DIST)
            if not t: return None, "Рядом никого нет"
            if t.shield: return None, "Он уже под защитой"
            t.shield = True; p.used = True
        elif act == "shoot":
            if p.sub != "guard": return None, "Ты не Охранник"
            if p.used: return None, "Выстрел уже потрачен"
            t = _nearest(lb, p, SHOOT_DIST)
            if not t: return None, "Рядом никого нет"
            p.used = True
            victim = t if t.role == "traitor" else p       # попал в предателя: он погибает; иначе погибает сам Охранник
            victim.alive = False
            _make_body(lb, victim)
            _ghost(lb, victim, now)
            _check_win(lb)
        elif act == "swap":
            if p.sub != "saboteur": return None, "Ты не Диверсант"
            if p.used: return None, "Обмен уже использован"
            t = _nearest(lb, p, AB_DIST["saboteur"])
            if not t: return None, "Рядом никого нет"
            p.used = True
            r1, s1, u1, sh1 = p.role, p.sub, p.used, p.shield
            r2, s2, u2, sh2 = t.role, t.sub, t.used, t.shield
            _set_role(p, r2, s2, "Роли обменялись: теперь ты " + (SUB_NAMES.get(s2) or ("Саботажник" if r2 == "traitor" else "Сотрудник")))
            p.used = u2; p.shield = sh2
            _set_role(t, r1, s1, "Диверсант поменялся с тобой ролью: теперь ты Диверсант")
            t.used = True
            if p.role == "traitor": p.kill_at = now + KILL_CD
            if t.role == "traitor": t.kill_at = now + KILL_CD
            _check_win(lb)
        elif act == "command":
            if p.sub != "general": return None, "Ты не Генерал"
            if p.used: return None, "Приказ уже отдан"
            t = _nearest(lb, p, AB_DIST["general"])
            if not t: return None, "Рядом никого нет"
            p.used = True
            new = arg if arg in GENERAL_ROLES else GENERAL_ROLES[_pick(len(GENERAL_ROLES))]
            _set_role(t, "crew", new, "Генерал назначил тебе роль: " + SUB_NAMES[new])
            _check_win(lb)
        elif act == "report":
            b = _near_body(lb, p)
            if not b: return None, "Рядом нет тела"
            dead = lb.players.get(b["uid"])
            _start_meeting(lb, now, p, "body", dead.name if dead else "")
        elif act == "button":
            if p.meetings <= 0: return None, "Ты уже вызывал собрание"
            if sb["act"] and sb["act"]["kind"] == "reactor": return None, "Реактор нестабилен: кнопка не работает"
            if _dist2(p.x, p.y, BUTTON_POS[0], BUTTON_POS[1]) > BUTTON_DIST ** 2: return None, "Подойди к кнопке"
            p.meetings -= 1
            _start_meeting(lb, now, p, "button")
        elif act == "sab":
            if p.role != "traitor": return None, "Ты не саботажник"
            if now < lb.started + SAB_FIRST or now < sb["cd"]: return None, "Саботаж ещё не готов"
            if sb["act"]: return None, "Сначала должны починить прошлую поломку"
            arg = str(arg or "")
            if arg.startswith("doors:"):
                room = arg[6:]
                if room not in DOORS or not DOORS[room]: return None, "Нет такой комнаты"
                if room in sb["doors"]: return None, "Двери там уже закрыты"
                sb["doors"][room] = now + DOOR_SEC; sb["cd"] = now + SAB_CD
            elif arg == "reactor":
                sb["act"] = {"kind": "reactor", "t0": now, "until": now + REACTOR_SEC, "fix": {"reactor_a": 0.0, "reactor_b": 0.0}}
            elif arg in ("lights", "comms"):
                sb["act"] = {"kind": arg, "t0": now, "until": None, "fix": {}}
                if arg == "comms":
                    for q in lb.players.values(): q.cur = None
            else:
                return None, "Неизвестный саботаж"
        elif act == "fix":
            a = sb["act"]; key = _fixable(lb, p)
            if not a or not key: return None, "Здесь нечего чинить"
            if a["kind"] == "reactor":
                a["fix"][key] = now + (ENG_HOLD if p.sub == "engineer" else REACTOR_HOLD)
                if all(a["fix"][k] > now for k in ("reactor_a", "reactor_b")): sb["act"] = None; sb["cd"] = now + SAB_CD
            else:
                sb["act"] = None; sb["cd"] = now + SAB_CD
        elif act == "vent":
            if p.role != "traitor": return None, "Люки только для саботажников"
            vid = _near_vent(p)
            if not vid: return None, "Рядом нет люка"
            p.vent = vid; p.x, p.y = VENTS[vid][0], VENTS[vid][1]; p.pop = now + POP_SEC; p.mv = False; p.lock = now + 1.0
        elif act == "vent_to":
            if not p.vent: return None, "Ты не в люке"
            tid = str(arg or "")
            if tid not in VENTS or tid == p.vent or VENTS[tid][3] != VENTS[p.vent][3]: return None, "Туда нельзя"
            p.vent = tid; p.x, p.y = VENTS[tid][0], VENTS[tid][1]; p.lock = now + 1.0
        elif act == "vent_out":
            if not p.vent: return None, "Ты не в люке"
            p.vent = None; p.pop = now + POP_SEC
        else:
            return None, "Неизвестное действие"
        return _view(lb, uid, now), None


def vote(uid, target):
    with _LOCK:
        now = time.time()
        lb = _lobby_of(uid)
        if not lb or uid not in lb.players: return None, "Ты не в комнате"
        _advance(lb, now)
        p = lb.players[uid]; p.last = now
        if lb.state != "meeting" or lb.meeting["stage"] != "vote": return None, "Сейчас не время голосовать"
        if not p.alive: return None, "Призраки не голосуют"
        if p.voted is not None: return None, "Ты уже проголосовал"
        if target:
            t = lb.players.get(target)
            if not t or not t.alive or target == uid: return None, "За этого игрока голосовать нельзя"
        p.voted = target or 0
        _advance(lb, now)
        return _view(lb, uid, now), None


def chat_precheck(uid, text):
    """Те же проверки, что у chat, но без записи: нужно, чтобы списать плату только за сообщение, которое пройдёт.
    Ответ: (чистый текст, {room, role, name}, ошибка)."""
    text = " ".join(str(text or "").replace("\u2063", "").split())[:CHAT_MAX]
    if not text: return None, None, "Пустое сообщение"
    with _LOCK:
        now = time.time()
        lb = _lobby_of(uid)
        if not lb or uid not in lb.players: return None, None, "Ты не в комнате"
        _advance(lb, now)
        p = lb.players[uid]
        if lb.state != "meeting" or lb.meeting["stage"] == "result": return None, None, "Чат работает только на собрании"
        if not p.alive: return None, None, "Призраки молчат"
        return text, {"room": lb.code, "role": p.role, "name": p.name}, None


def chat(uid, text):
    text = " ".join(str(text or "").replace("\u2063", "").split())[:CHAT_MAX]
    if not text: return None, "Пустое сообщение"
    with _LOCK:
        now = time.time()
        lb = _lobby_of(uid)
        if not lb or uid not in lb.players: return None, "Ты не в комнате"
        _advance(lb, now)
        p = lb.players[uid]; p.last = now
        if lb.state != "meeting" or lb.meeting["stage"] == "result": return None, "Чат работает только на собрании"
        if not p.alive: return None, "Призраки молчат"
        lb.chat_seq += 1
        lb.chat.append({"id": lb.chat_seq, "u": uid, "name": p.name, "text": text})
        del lb.chat[:-CHAT_KEEP * 2]
        return _view(lb, uid, now), None


def _accept_pos(p, px, py, dt, doors):
    """Положение, которое прислал клиент (он предсказывает ход сам): принимаем, если до него можно дойти за прошедшее время
    и по пути нет стен. Так сервер не отстаёт от клиента и не «телепортирует» игрока назад."""
    if px is None or py is None or time.time() < p.lock: return False
    d = math.hypot(px - p.x, py - p.y)
    if d < 1e-6: return True
    if d > SPEED * min(max(dt, 0.0), 4.0) * 1.35 + 30: return False
    if not free(px, py, doors): return False
    # прямая может задеть угол, когда клиент скользил вдоль стены (ход по осям отдельно): пробуем и два «уголка»
    if not (_seg_free(p.x, p.y, px, py, doors) or _seg_free(p.x, p.y, px, p.y, doors) and _seg_free(px, p.y, px, py, doors)
            or _seg_free(p.x, p.y, p.x, py, doors) and _seg_free(p.x, py, px, py, doors)): return False
    p.x, p.y = px, py
    return True


def _seg_free(ax, ay, bx, by, doors):
    d = math.hypot(bx - ax, by - ay)
    n = max(1, int(d // 8))
    for i in range(1, n + 1):
        t = i / n
        if not free(ax + (bx - ax) * t, ay + (by - ay) * t, doors): return False
    return True


def tick(uid, dx, dy, px=None, py=None):
    """Досчитать движение игрока и отдать картину вокруг него."""
    with _LOCK:
        now = time.time(); _reap(now)
        lb = _lobby_of(uid)
        if not lb or uid not in lb.players: return None
        p = lb.players[uid]
        _advance(lb, now)
        if lb.state == "playing":
            dt = min(max(now - p.last_move, 0.0), MAX_DT)
            if p.vent:
                dx = dy = 0.0                                      # в люке стоят на месте
            elif p.alive:
                doors = _closed_doors(lb, now)
                if not _accept_pos(p, px, py, now - p.last_move, doors):
                    p.x, p.y = step(p.x, p.y, dx, dy, dt, doors)
            elif px is not None and py is not None and now >= p.lock and 0 <= px <= W and 0 <= py <= H and math.hypot(px - p.x, py - p.y) <= SPEED * min(max(now - p.last_move, 0.0), 4.0) * 1.35 + 30:
                p.x, p.y = px, py                                  # призрак: положение от клиента, стены не проверяем
            else:                                                  # призраки проходят сквозь стены и мебель
                ln = math.hypot(dx, dy)
                if ln > 1e-6:
                    if ln > 1: dx, dy = dx / ln, dy / ln
                    p.x = min(max(p.x + dx * SPEED * dt, 0), W); p.y = min(max(p.y + dy * SPEED * dt, 0), H)
            p.mv = math.hypot(dx, dy) > 0.05
            if abs(dx) > 0.05: p.face = 1 if dx > 0 else -1
        p.last_move = now; p.last = now
        return _view(lb, uid, now)
