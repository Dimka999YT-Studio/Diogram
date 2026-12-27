"""Diogram Space Station (версия 0.1): лобби и свободная ходьба по карте «Офисная станция».

Всё хранится в памяти процесса (как «печатает…», лобби игры в прятки и командная Dio Game): сервис работает одним
процессом gunicorn. Сервер авторитетен: клиент шлёт только направление движения (dx, dy), позиции считает сервер
по тем же правилам коллизий, что описаны в карте (MAP отдаётся клиенту, чтобы он предсказывал свой ход).
Ролей, убийств, собраний и заданий в версии 0.1 нет: после «Старт» игроки просто ходят по станции.
Аккаунт @Diogramchik (id 1000028) это бот-анонсёр, как @Games у Dio Game.
"""
import math
import secrets
import threading
import time

BOT_ID = 1000028
INVITE_TEXT = ("🚀 Diogram Space Station\n\nСтанция, экипаж и один предатель среди своих. Собери друзей в комнате "
               "(код из 5 букв) или найди открытую комнату в списке. Версия 0.1: лобби и ходьба по станции.")

W, H = 1880, 1180
PLAYER_R = 14
SPEED = 170.0            # пикселей в секунду
MAX_DT = 0.3             # дольше этого за один запрос мир не досчитывается (защита от «телепорта» после паузы)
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
_WALK = [(r["x"], r["y"], r["w"], r["h"]) for r in ROOMS] + list(CORRIDORS)

MAP = {
    "w": W, "h": H, "r": PLAYER_R, "speed": SPEED, "vis": VIS_R, "spawn": list(SPAWN),
    "rooms": ROOMS, "corridors": [list(c) for c in CORRIDORS],
    "solids": [list(s) for s in SOLIDS],
}


def _in_walk(x, y):
    for rx, ry, rw, rh in _WALK:
        if rx <= x <= rx + rw and ry <= y <= ry + rh: return True
    return False


def free(x, y):
    """Можно ли стоять кружком PLAYER_R в точке (x, y): центр и четыре края внутри комнат/проходов, мебель не задета."""
    r = PLAYER_R
    for px, py in ((x, y), (x - r, y), (x + r, y), (x, y - r), (x, y + r)):
        if not _in_walk(px, py): return False
    for sx, sy, sw, sh, _k in SOLIDS:
        nx = min(max(x, sx), sx + sw); ny = min(max(y, sy), sy + sh)
        if (x - nx) ** 2 + (y - ny) ** 2 < r * r: return False
    return True


def step(x, y, dx, dy, dt):
    """Сдвиг на dt секунд в направлении (dx, dy); по осям отдельно, чтобы скользить вдоль стен."""
    ln = math.hypot(dx, dy)
    if ln < 1e-6: return x, y
    if ln > 1.0: dx, dy = dx / ln, dy / ln
    dt = min(max(dt, 0.0), MAX_DT)
    nx, ny = x + dx * SPEED * dt, y + dy * SPEED * dt
    if free(nx, ny): return nx, ny
    if free(nx, y): return nx, y
    if free(x, ny): return x, ny
    return x, y


# ---------------- лобби ----------------
class Player:
    __slots__ = ("uid", "name", "tone", "tie", "x", "y", "face", "mv", "last", "last_move", "dx", "dy")

    def __init__(self, uid, name, tie):
        self.uid = uid; self.name = name; self.tone = 0; self.tie = tie
        self.x, self.y = SPAWN; self.face = 1; self.mv = False
        self.last = time.time(); self.last_move = self.last; self.dx = 0.0; self.dy = 0.0


class Lobby:
    def __init__(self, code, host, public):
        self.code = code; self.host = host; self.public = public
        self.state = "lobby"      # lobby | playing
        self.players = {}         # uid -> Player, порядок вставки = порядок входа
        self.created = time.time()
        self.test = False         # тестовый запуск владельцем: можно начать без набора игроков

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
    elif lb.host == uid:
        lb.host = next(iter(lb.players))      # права получает самый давний игрок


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


def _roster(lb):
    return [{"id": p.uid, "name": p.name, "tone": p.tone, "tie": p.tie, "host": p.uid == lb.host} for p in lb.players.values()]


def _view(lb, uid, with_pos):
    me = lb.players[uid]
    st = {"in_lobby": True, "code": lb.code, "state": lb.state, "public": lb.public, "host": lb.host == uid,
          "me": uid, "min": 1 if lb.test else MIN_PLAYERS, "max": MAX_PLAYERS, "players": _roster(lb)}
    if with_pos:
        st["x"], st["y"] = round(me.x, 1), round(me.y, 1)
        others = []
        for p in lb.players.values():
            if p.uid == uid: continue
            if (p.x - me.x) ** 2 + (p.y - me.y) ** 2 <= VIS_R * VIS_R:
                others.append({"id": p.uid, "x": round(p.x, 1), "y": round(p.y, 1), "f": p.face, "mv": p.mv})
        st["others"] = others
    return st


def state(uid):
    """Состояние лобби игрока (опрос ожидания). Без лобби: None."""
    with _LOCK:
        now = time.time(); _reap(now)
        lb = _lobby_of(uid)
        if not lb or uid not in lb.players: return None
        lb.players[uid].last = now
        return _view(lb, uid, lb.state == "playing")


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
        return _view(lb, uid, False), None


def set_public(uid, public):
    with _LOCK:
        lb = _lobby_of(uid)
        if not lb: return None, "Ты не в комнате"
        if lb.host != uid: return None, "Это может только хост"
        lb.public = bool(public)
        return _view(lb, uid, False), None


def start(uid, role):
    with _LOCK:
        lb = _lobby_of(uid)
        if not lb: return None, "Ты не в комнате"
        if lb.host != uid: return None, "Начать может только хост"
        if lb.state != "lobby": return None, "Игра уже идёт"
        lb.test = role in STAFF_TEST_ROLES
        need = 1 if lb.test else MIN_PLAYERS
        if len(lb.players) < need: return None, "Нужно минимум %d игрока(ов)" % need
        n = len(lb.players); now = time.time()
        for i, p in enumerate(lb.players.values()):       # игроки встают кольцом вокруг кнопки
            a = 2 * math.pi * i / max(n, 1)
            p.x, p.y = SPAWN[0] + math.cos(a) * 120, SPAWN[1] + math.sin(a) * 100
            while not free(p.x, p.y): p.x, p.y = SPAWN[0] + secrets.randbelow(200) - 100, SPAWN[1] + 130
            p.mv = False; p.last_move = now; p.dx = p.dy = 0.0
        lb.state = "playing"
        return _view(lb, uid, True), None


def stop(uid):
    """Хост возвращает комнату в лобби."""
    with _LOCK:
        lb = _lobby_of(uid)
        if not lb: return None, "Ты не в комнате"
        if lb.host != uid: return None, "Это может только хост"
        lb.state = "lobby"
        return _view(lb, uid, False), None


def tick(uid, dx, dy):
    """Досчитать движение игрока и отдать картину вокруг него."""
    with _LOCK:
        now = time.time(); _reap(now)
        lb = _lobby_of(uid)
        if not lb or uid not in lb.players: return None
        p = lb.players[uid]
        if lb.state == "playing":
            dt = now - p.last_move
            p.x, p.y = step(p.x, p.y, dx, dy, dt)
            ln = math.hypot(dx, dy)
            p.mv = ln > 0.05
            if abs(dx) > 0.05: p.face = 1 if dx > 0 else -1
        p.last_move = now; p.last = now
        return _view(lb, uid, lb.state == "playing")
