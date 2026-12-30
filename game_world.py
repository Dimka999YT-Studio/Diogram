"""Мультиплеерный мир сезонной игры: лобби, карта, движение, коробки, поимка, итоги раунда.

Всё хранится в памяти процесса (как «печатает…» и лимиты): сервис работает одним процессом gunicorn.
Сервер авторитетен: клиент шлёт только направление движения и «сломать коробку», позиции, поимку,
облачка и итоги считает сервер. Время идёт «лениво»: мир досчитывается при каждом запросе игрока.
"""
import math
import random
import threading
import time

W, H = 1400, 900
PLAYER_R = 14
HIDER_SPEED = 150.0
SEEKER_SPEED = 140.0
VIS_R = 260.0            # туман: дальше этого радиуса игрок других не видит
BUSH_REVEAL = 70.0       # спрятавшегося в кусте видно только вплотную
CATCH_DIST = 30.0        # касание искателем
NEON_DIST = 100.0        # искатель ближе этого (около 5 шагов): у прячущегося он светится радужным неоном
CLOUD_PICK = 28.0
BOX_RANGE = 70.0
GIFTS = 10               # новогодние подарки: каждый снимает искателю 10 HP, 10 штук = искатель уничтожен
GIFT_TIME = 5.0          # обычный подарок открывается 5 секунд
GIFT_GUN_TIME = 10.0     # подарок с ледяной пушкой: 10 секунд
GUN_GIFTS = 3            # сколько подарков за раунд с пушкой (случайные)
BOX_TIME = GIFT_TIME     # для клиента (в карте)
BOX_DAMAGE = 10
SEEKER_HP = 100
PEEK_TIME = 10.0         # искатель заглядывает в подарок: нужно стоять рядом 10 секунд
ROUND_SEC = 600          # 10 минут
CAGE_R = 24
CAGE_RANGE = 62.0        # выпустить из клетки ключом можно, стоя ближе этого; ловушка срабатывает при наступании (CAGE_R)
CAGE_WAIT = 300          # ждать в клетке 5 минут, потом выпускают сами
GUN_RANGE = 420.0        # ледяная пушка бьёт по прямой: 1 патрон, можно промахнуться
GUN_HIT_W = 22.0
GUN_FREEZE = 60.0        # заморозка искателя пушкой
KEY_FREEZE = 30.0        # заморозка брошенным ключом
KEY_SPEED = 260.0        # ключ-человечек быстрее искателя и всегда догоняет
KEY_HIT = 14.0
FREEZE_IMMUNE = 15.0     # после разморозки искателя нельзя заморозить снова (иначе его держали бы всю игру)
SHOT_SHOW = 1.5
FREEZE_SEC = 8           # в начале раунда искатели стоят, прячущиеся разбегаются
START_DELAY = 12         # когда в лобби есть искатель и прячущийся, раунд стартует через столько секунд
FULL_START_DELAY = 3
MAX_PLAYERS = 5
MAX_LOBBIES = 5
IDLE_KICK = 15           # нет запросов дольше этого: игрок вышел
ENDED_KEEP = 45          # сколько лобби с итогами живёт после конца раунда
CLOUDS_ON_MAP = 9
MAX_CLOUDS_PER_GAME = 10
CHAT_MAX_LEN = 100       # символов в сообщении чата лобби
CHAT_KEEP = 30           # сколько сообщений помнит лобби
CHAT_SEND = 12           # сколько последних сообщений уходит игроку в каждом ответе
WIN_BONUS = 1


# ---------------- карта сезона 2 «Прощальная» (зима, новогодняя ночь) ----------------
# Данные из Secret-Diogram-/maps/newyear-2026-farewell/newyear_map.html (seed 20261231), выгружены один раз и лежат здесь как есть.
# Осенняя карта сезона 1 (seed 20261103) сохранена в Secret-Diogram-/archive/season1-autumn-2026/.
# ёлки: (x, y, r, big, size, hue); снеговики и фонари: (x, y, r, kind), kind 2 снеговик, 3 фонарь; все они непроходимы.
WINTER = {
    "trees": [(700, 440, 32, 1, 1.9, 0), (358, 297, 19, 0, 1.13, 167), (1082, 556, 16, 0, 0.9, 250), (1007, 785, 21, 0, 1.33, 98), (924, 103, 15, 0, 0.84, 31), (934, 319, 17, 0, 1.01, 250), (1205, 801, 16, 0, 0.89, 53), (89, 381, 20, 0, 1.22, 44), (1300, 673, 15, 0, 0.84, 286), (1296, 353, 21, 0, 1.34, 333), (356, 535, 15, 0, 0.85, 25), (806, 652, 16, 0, 0.91, 302), (137, 191, 18, 0, 1.09, 50), (531, 719, 17, 0, 0.96, 123), (93, 588, 16, 0, 0.9, 190), (604, 242, 19, 0, 1.15, 283), (929, 488, 20, 0, 1.22, 312), (1112, 94, 17, 0, 1.01, 34)],
    "snowmen": [(563, 580, 17, 2), (809, 265, 17, 2), (1078, 335, 17, 2)],
    "lamps": [(110, 110, 5, 3), (1290, 110, 5, 3), (110, 790, 5, 3), (1290, 790, 5, 3), (700, 175, 5, 3), (380, 450, 5, 3), (1020, 450, 5, 3), (700, 745, 5, 3)],
    "bushes": [(446, 795, 28), (486, 433, 29), (221, 565, 25), (130, 464, 30), (376, 438, 33), (765, 523, 34), (760, 152, 26), (1306, 153, 34), (930, 214, 26), (1104, 215, 27), (225, 145, 29), (658, 319, 27), (1173, 555, 26), (699, 675, 32)],
    # 10 новогодних подарков разбросаны по всей карте (минимум 230 между собой), 8 мест, где может появиться клетка (в раунде выбираются 1-3)
    "boxes": [{'id': 1, 'x': 858, 'y': 401}, {'id': 2, 'x': 141, 'y': 295}, {'id': 3, 'x': 423, 'y': 649}, {'id': 4, 'x': 143, 'y': 718}, {'id': 5, 'x': 1138, 'y': 500}, {'id': 6, 'x': 1235, 'y': 270}, {'id': 7, 'x': 1020, 'y': 701}, {'id': 8, 'x': 991, 'y': 185}, {'id': 9, 'x': 316, 'y': 126}, {'id': 10, 'x': 480, 'y': 365}],
    "cage_spots": [(518, 488), (192, 411), (466, 147), (1259, 485), (303, 768), (882, 583), (728, 338), (1175, 691)],
    "flakes": [(621, 403), (1118, 506), (364, 753), (606, 174), (179, 89), (365, 369), (1333, 557), (649, 604), (922, 709)],
    "pond": {'x': 235, 'y': 690, 'rx': 125, 'ry': 64},
    "seeker": (700, 70),
    "hiders": [(560, 835), (700, 850), (840, 835), (700, 800)],
}


def _build_map():
    rnd = random.Random(20261231)
    solid = [(t[0], t[1], t[2], 1 if t[3] else 0) for t in WINTER["trees"]] + list(WINTER["snowmen"]) + list(WINTER["lamps"])
    snow = [(rnd.randint(0, W), rnd.randint(0, H), rnd.randint(18, 60)) for _ in range(26)]   # сугробы для фона
    return {"w": W, "h": H, "trees": solid, "bushes": list(WINTER["bushes"]), "boxes": [dict(b) for b in WINTER["boxes"]],
            "spawns": list(WINTER["hiders"]), "cage_spots": list(WINTER["cage_spots"]), "snow": snow, "flakes": list(WINTER["flakes"]), "pond": dict(WINTER["pond"]),
            "start": WINTER["seeker"], "theme": "winter", "vis_r": VIS_R, "box_time": BOX_TIME, "box_range": BOX_RANGE, "cage_r": CAGE_R, "cage_range": CAGE_RANGE, "gun_range": GUN_RANGE,
            "player_r": PLAYER_R, "neon_dist": NEON_DIST, "hider_speed": HIDER_SPEED, "seeker_speed": SEEKER_SPEED}

MAP = _build_map()


def public_map():
    m = dict(MAP)
    m["trees"] = [list(t) for t in MAP["trees"]]; m["bushes"] = [list(b) for b in MAP["bushes"]]
    m["snow"] = [list(s) for s in MAP["snow"]]; m["spawns"] = []; m["cage_spots"] = []; m["start"] = list(MAP["start"])
    m["deco_trees"] = [list(t) for t in WINTER["trees"]]       # ёлки для отрисовки: x, y, r, big, size, hue
    m["flakes"] = []   # положение облачков (снежинок) игроку приходит в состоянии раунда, на карте их не отдаём
    return m


def _in_bush(x, y):
    return any(math.hypot(x - bx, y - by) < br for bx, by, br in MAP["bushes"])


def _push_out(x, y, extra_circles=()):
    for c in list(MAP["trees"]) + list(extra_circles):
        ox, oy, orr = c[0], c[1], c[2]
        d = math.hypot(x - ox, y - oy); need = PLAYER_R + orr
        if d < need:
            if d < 1e-6: x += need; continue
            x = ox + (x - ox) / d * need; y = oy + (y - oy) / d * need
    return min(max(x, PLAYER_R), W - PLAYER_R), min(max(y, PLAYER_R), H - PLAYER_R)


class Player:
    def __init__(self, uid, name, staff, now):
        self.uid, self.name, self.staff = uid, name, staff
        self.role = "seeker" if staff else "hider"
        self.x = self.y = 0.0
        self.dx = self.dy = 0.0
        self.seen = now
        self.pos_at = 0.0
        self.pos_lock = 0.0   # до этого времени позицию от клиента не берём (сервер сам переставил)
        self.caught = False
        self.clouds = 0
        self.breaking = None
        self.helper = False        # помощник искателя (вышел из клетки искателем)
        self.cage = None           # id клетки, если сидит в ней
        self.cage_mode = "timer"   # timer: ждать 5 минут, key: ждать игрока с ключом
        self.cage_at = 0.0
        self.lost = 0              # облачка, оставшиеся «в клетке»: вернутся, если выпустят
        self.gun = 0               # патроны ледяной пушки
        self.frozen_until = 0.0
        self.immune_until = 0.0
        self.peeked = set()        # подарки, в которые заглянул этот искатель
        self.peeking = None        # (id подарка, время начала)
        self.face = (0.0, 1.0)     # куда смотрит (последнее движение)


class Lobby:
    def __init__(self, num, now):
        self.num = num
        self.state = "waiting"          # waiting -> playing -> ended
        self.players = {}
        self.created = now
        self.start_at = None
        self.round_start = self.round_end = None
        self.boxes = []
        self.cages = []
        self.keys_fly = []
        self.shots = []
        self.shot_id = 0
        self.clouds = []
        self.seeker_hp = SEEKER_HP
        self.last_step = now
        self.result = None
        self.ended_at = None
        self.events = []
        self.ev_id = 0
        self.chat = []
        self.chat_id = 0
        self.lock = threading.Lock()

    def event(self, text):
        self.ev_id += 1; self.events.append({"id": self.ev_id, "text": text}); self.events = self.events[-8:]

    def say(self, p, text):
        self.chat_id += 1
        self.chat.append({"id": self.chat_id, "uid": p.uid, "name": p.name, "role": p.role, "caught": p.caught, "text": text})
        self.chat = self.chat[-CHAT_KEEP:]

    def seekers(self): return [p for p in self.players.values() if p.role == "seeker"]
    def real_seekers(self): return [p for p in self.players.values() if p.role == "seeker" and not p.helper]
    def hiders(self): return [p for p in self.players.values() if p.role == "hider"]


class Hub:
    """consume(uid) -> bool: списать попытку; credit(uid, clouds): начислить облачки. Оба вызываются под замком лобби."""
    def __init__(self, consume=None, credit=None, clock=time.time, key_use=None):
        self.lobbies = {}
        self.user_lobby = {}
        self.lock = threading.Lock()
        self.consume = consume or (lambda uid: True)
        self.credit = credit or (lambda uid, n: None)
        self.clock = clock
        self.key_use = key_use    # key_use(uid) -> bool: списать ключ (донат-предмет); None = ключей пока нет ни у кого

    # ----- вход / выход -----
    def slots(self):
        now = self.clock()
        with self.lock:
            self._cleanup(now)
            out = []
            for n in range(1, MAX_LOBBIES + 1):
                lb = self.lobbies.get(n)
                if not lb: out.append({"num": n, "state": "empty", "players": 0, "seeker": False, "max": MAX_PLAYERS}); continue
                out.append({"num": n, "state": "waiting" if lb.state == "starting" else lb.state, "players": len(lb.players), "seeker": bool(lb.seekers()), "max": MAX_PLAYERS})
            return out

    def _cleanup(self, now):
        for n, lb in list(self.lobbies.items()):
            dead = lb.state == "ended" and lb.ended_at is not None and now - lb.ended_at > ENDED_KEEP
            empty = not lb.players
            # раунд, у которого все игроки пропали (закрыли вкладку), иначе вечно занимал бы лобби: выкидывать некому, тиков нет
            stale = bool(lb.players) and all(now - pl.seen > IDLE_KICK + 5 for pl in list(lb.players.values()))
            if dead or empty or stale:
                for uid in [u for u, num in self.user_lobby.items() if num == n]: self.user_lobby.pop(uid, None)
                self.lobbies.pop(n, None)

    def join(self, uid, name, staff, wanted=None):
        """Возвращает (лобби, ошибка)."""
        now = self.clock()
        with self.lock:
            self._cleanup(now)
            cur = self.user_lobby.get(uid)
            if cur is not None:
                lb = self.lobbies.get(cur)
                if lb and lb.state != "ended" and uid in lb.players:
                    lb.players[uid].seen = now; return lb, None
                self.user_lobby.pop(uid, None)
                if lb and uid in lb.players and lb.state == "ended": lb.players.pop(uid, None)

            def can_join(lb):
                if lb.state != "waiting" or len(lb.players) >= MAX_PLAYERS: return False
                if staff: return True
                return bool(lb.seekers()) or len(lb.players) < MAX_PLAYERS - 1   # последнее место держим для искателя
            target = None
            if wanted is not None:
                lb = self.lobbies.get(wanted)
                if wanted < 1 or wanted > MAX_LOBBIES: return None, "Такого лобби нет"
                if lb is None:
                    target = self._create(wanted, now)
                elif can_join(lb): target = lb
                else: return None, "В это лобби сейчас не войти (идёт раунд или оно заполнено)"
            else:
                cands = [lb for lb in self.lobbies.values() if can_join(lb)]
                if cands:
                    if staff: cands.sort(key=lambda l: (bool(l.seekers()), -len(l.players)))   # сначала туда, где ждут искателя
                    else: cands.sort(key=lambda l: (not l.seekers(), -len(l.players)))
                    target = cands[0]
                else:
                    free = [n for n in range(1, MAX_LOBBIES + 1) if n not in self.lobbies]
                    if not free: return None, "Все лобби заняты, попробуй чуть позже"
                    target = self._create(free[0], now)
            target.players[uid] = Player(uid, name, staff, now)
            self.user_lobby[uid] = target.num
            target.event(f"{name} вошёл в лобби")
            return target, None

    def _create(self, num, now):
        lb = Lobby(num, now); self.lobbies[num] = lb; return lb

    def leave(self, uid):
        with self.lock:
            num = self.user_lobby.pop(uid, None)
            lb = self.lobbies.get(num) if num else None
        if not lb: return
        with lb.lock:
            p = lb.players.pop(uid, None)
            if p and lb.state != "ended": lb.event(f"{p.name} вышел")

    def chat(self, uid, text):
        """Сообщение в чат своего лобби. Возвращает (ok, ошибка, (лобби, имя, роль, текст))."""
        lb = self.lobby_of(uid)
        if not lb: return False, "Ты не в лобби", None
        text = " ".join(str(text or "").replace("\u2063", "").split())[:CHAT_MAX_LEN]
        if not text: return False, "Пустое сообщение", None
        with lb.lock:
            p = lb.players.get(uid)
            if not p: return False, "Ты не в лобби", None
            lb.say(p, text)
            rec = (lb.num, p.name, p.role, text)
        return True, None, rec

    def lobby_of(self, uid):
        with self.lock:
            num = self.user_lobby.get(uid)
            return self.lobbies.get(num) if num else None

    # ----- ход времени -----
    def tick(self, uid, dx, dy, brk=None, act=None, px=None, py=None):
        """Один запрос игрока: применить ввод, досчитать мир, вернуть состояние. None, если игрок не в лобби."""
        lb = self.lobby_of(uid)
        if not lb: return None
        now = self.clock()
        with lb.lock:
            p = lb.players.get(uid)
            if not p: return None
            p.seen = now
            l = math.hypot(dx, dy)
            p.dx, p.dy = (dx / l, dy / l) if l > 1e-6 else (0.0, 0.0)
            if l > 1e-6: p.face = (p.dx, p.dy)
            prev = p.pos_at; p.pos_at = now
            self._step(lb, now)       # сначала досчитываем мир до «сейчас», потом применяем действие игрока
            self._accept_pos(lb, p, px, py, now - prev if prev else 0.0, now)
            if brk: self._start_break(lb, p, brk, now)
            if act: self._act(lb, p, act, now)
            if uid not in lb.players: return None
            return self._state(lb, p, now)

    def _accept_pos(self, lb, p, px, py, dt, now):
        """Положение от клиента (он предсказывает ход сам): принимаем, если дойти можно за прошедшее время и мимо деревьев и коробок.
        Тогда сервер не отстаёт и не «телепортирует» игрока назад."""
        if px is None or py is None or lb.state != "playing" or p.caught: return
        if now < p.pos_lock: return
        if p.role == "seeker" and (now < lb.round_start + FREEZE_SEC or now < p.frozen_until): return
        sp = SEEKER_SPEED if p.role == "seeker" else HIDER_SPEED
        d = math.hypot(px - p.x, py - p.y)
        if d < 1e-6: return
        if d > sp * min(max(dt, 0.0), 4.0) * 1.35 + 30: return
        solids = self._solids(lb)

        def seg(ax, ay, bx, by):
            n = max(1, int(math.hypot(bx - ax, by - ay) // 8))
            for i in range(1, n + 1):
                f = i / n; x, y = ax + (bx - ax) * f, ay + (by - ay) * f
                cx, cy = _push_out(x, y, solids)
                if abs(cx - x) > 0.5 or abs(cy - y) > 0.5: return False
            return True
        # прямая может задеть дерево, когда клиент обходил его скольжением: пробуем и два «уголка»
        def slide():                       # идём к точке клиента шагами, как он сам, с выталкиванием из деревьев
            n = max(1, int(d // 4)); x, y = p.x, p.y
            for _ in range(n + 6):
                ddx, ddy = px - x, py - y; dd = math.hypot(ddx, ddy)
                if dd <= 4: return True
                s = min(4.0, dd); x, y = _push_out(x + ddx / dd * s, y + ddy / dd * s, solids)
            return math.hypot(px - x, py - y) <= 6
        if not (seg(p.x, p.y, px, py) or seg(p.x, p.y, px, p.y) and seg(px, p.y, px, py)
                or seg(p.x, p.y, p.x, py) and seg(p.x, py, px, py) or slide()): return
        p.x, p.y = px, py

    def _start_break(self, lb, p, box_id, now):
        if lb.state != "playing" or p.role != "hider" or p.caught: return
        box = next((b for b in lb.boxes if b["id"] == box_id), None)
        if not box or box["broken"] or box["by"] not in (None, p.uid): return
        if math.hypot(p.x - box["x"], p.y - box["y"]) > BOX_RANGE: return
        for b in lb.boxes:            # один человек ломает одну коробку
            if b["by"] == p.uid and b is not box: b["by"] = None; b["start"] = None
        box["by"] = p.uid; box["start"] = now; p.breaking = box_id


    # ----- действия игрока -----
    def _cage_of(self, lb, cid):
        return next((c for c in lb.cages if c["id"] == cid), None)

    def _release(self, lb, p, why):
        c = self._cage_of(lb, p.cage)
        p.caught = False; p.cage = None
        if c: p.x, p.y = _push_out(c["x"], c["y"] + CAGE_R + PLAYER_R + 6, self._solids(lb))
        p.pos_lock = self.clock() + 1.0
        if p.lost: p.clouds = min(MAX_CLOUDS_PER_GAME - WIN_BONUS, p.clouds + p.lost)
        p.lost = 0
        lb.event(f"{p.name} на свободе ({why})")

    def _cage_in(self, lb, p, c, now):
        p.caught = True; p.cage = c["id"]; p.cage_mode = "timer"; p.cage_at = now
        p.lost = p.clouds; p.clouds = 0; p.dx = p.dy = 0.0
        p.x, p.y = c["x"], c["y"]
        if p.breaking:
            for b in lb.boxes:
                if b["by"] == p.uid: b["by"] = None; b["start"] = None
            p.breaking = None

    def _freeze(self, lb, s, secs, now):
        """Заморозить искателя. False, если у него иммунитет после прошлой заморозки."""
        if now < s.immune_until: return False
        s.frozen_until = now + secs; s.immune_until = s.frozen_until + FREEZE_IMMUNE
        s.dx = s.dy = 0.0
        return True

    def _act(self, lb, p, act, now):
        if lb.state != "playing": return
        if now < lb.round_start + FREEZE_SEC and p.role == "seeker": return
        # заглянуть в подарок (искатель и помощник): стоять рядом PEEK_TIME секунд
        pk = act.get("peek")
        if pk and p.role == "seeker":
            box = next((b for b in lb.boxes if b["id"] == pk and not b["broken"]), None)
            if box and pk not in p.peeked and math.hypot(p.x - box["x"], p.y - box["y"]) <= BOX_RANGE:
                p.peeking = (pk, now)
        if p.role == "hider" and not p.caught:
            fire = act.get("fire")
            if fire and p.gun > 0:
                self._fire(lb, p, fire, now)
            key = act.get("key")
            if key and self.key_use is not None:
                self._use_key(lb, p, key, act, now)
        elif p.role == "hider" and p.caught:
            mode = act.get("mode")
            if mode in ("timer", "key"): p.cage_mode = mode
            if act.get("helper"):
                c = self._cage_of(lb, p.cage)
                p.role = "seeker"; p.helper = True; p.caught = False; p.cage = None; p.lost = 0; p.cage_mode = "timer"
                if c: p.x, p.y = _push_out(c["x"], c["y"] + CAGE_R + PLAYER_R + 6, self._solids(lb))
                p.pos_lock = self.clock() + 1.0
                p.frozen_until = 0.0
                lb.event(f"{p.name} стал помощником искателя")

    def _fire(self, lb, p, fire, now):
        try: ax, ay = float(fire[0]), float(fire[1])
        except (TypeError, ValueError, IndexError, KeyError): ax, ay = p.face
        l = math.hypot(ax, ay)
        if not (l > 1e-6) or l == float("inf"): ax, ay = p.face; l = math.hypot(ax, ay) or 1.0
        ax, ay = ax / l, ay / l
        p.gun = 0
        best = None
        for s in lb.seekers():
            rx, ry = s.x - p.x, s.y - p.y
            along = rx * ax + ry * ay
            if along < 0 or along > GUN_RANGE: continue
            if abs(rx * ay - ry * ax) > GUN_HIT_W + PLAYER_R * 0.5: continue
            if best is None or along < best[0]: best = (along, s)
        lb.shot_id += 1
        shot = {"id": lb.shot_id, "t": now, "x1": p.x, "y1": p.y, "x2": p.x + ax * GUN_RANGE, "y2": p.y + ay * GUN_RANGE, "hit": False}
        if best:
            s = best[1]
            if self._freeze(lb, s, GUN_FREEZE, now):
                shot["hit"] = True; shot["x2"], shot["y2"] = s.x, s.y
                lb.event(f"{p.name} заморозил {s.name} на {int(GUN_FREEZE)} с!")
            else:
                lb.event(f"{p.name} попал в {s.name}, но он ещё не отошёл от заморозки")
        else:
            lb.event(f"{p.name} выстрелил из ледяной пушки: мимо")
        lb.shots.append(shot); lb.shots = lb.shots[-6:]

    def _use_key(self, lb, p, key, act, now):
        if key == "free":
            tid = act.get("target")
            t = lb.players.get(tid)
            if not t or t.role != "hider" or not t.caught or t.cage is None: return
            c = self._cage_of(lb, t.cage)
            if not c or math.hypot(p.x - c["x"], p.y - c["y"]) > CAGE_RANGE + 20: return
            if not self.key_use(p.uid): return
            self._release(lb, t, f"выпустил {p.name}")
        elif key == "open":
            box = next((b for b in lb.boxes if not b["broken"] and math.hypot(p.x - b["x"], p.y - b["y"]) <= BOX_RANGE), None)
            if not box: return
            if not self.key_use(p.uid): return
            box["by"] = p.uid; box["start"] = now - 99.0     # на ближайшем шаге откроется
            p.breaking = box["id"]
        elif key == "throw":
            seekers = [s for s in lb.seekers() if now >= s.immune_until]
            if not seekers: return
            s = min(seekers, key=lambda s: math.hypot(p.x - s.x, p.y - s.y))
            if not self.key_use(p.uid): return
            lb.keys_fly.append({"id": lb.shot_id + len(lb.keys_fly) + int(now * 1000) % 100000, "x": p.x, "y": p.y, "target": s.uid, "by": p.name})
            lb.keys_fly = lb.keys_fly[-12:]

    def _solids(self, lb):
        return [(b["x"], b["y"], 18) for b in lb.boxes if not b["broken"]]     # клетки проходимые: это ловушки

    def _step(self, lb, now):
        if lb.state == "ended": return
        # вылетевшие (нет запросов)
        for uid, pl in list(lb.players.items()):
            if now - pl.seen > IDLE_KICK:
                lb.players.pop(uid, None)
                if self.user_lobby.get(uid) == lb.num: self.user_lobby.pop(uid, None)
                lb.event(f"{pl.name} отключился")
        if lb.state == "waiting":
            has = bool(lb.seekers()) and bool(lb.hiders())
            if not has: lb.start_at = None
            else:
                target = now + (FULL_START_DELAY if len(lb.players) >= MAX_PLAYERS else START_DELAY)
                if lb.start_at is None or target < lb.start_at: lb.start_at = target
                if now >= lb.start_at: self._start_round(lb, now)
            lb.last_step = now
            return
        # playing: моделируем шагами по 50 мс, не больше 2 секунд за раз
        t = max(lb.last_step, now - 2.0)
        while t < now - 1e-9:
            dt = min(0.05, now - t); t += dt
            self._simulate(lb, t, dt)
            if lb.state == "ended": return
        lb.last_step = now
        self._check_end(lb, now)

    def _start_round(self, lb, now):
        # Сначала закрываем вход: join смотрит на state под self.lock, поэтому после этого в лобби уже никто не добавится,
        # и все прячущиеся, которым спишется попытка, учтены. Раньше join мог вставить игрока посреди списания:
        # он играл раунд без траты попытки и получал облачка.
        with self.lock: lb.state = "starting"
        try:
            for p in list(lb.hiders()):
                if not p.staff and not self.consume(p.uid):
                    lb.players.pop(p.uid, None); self.user_lobby.pop(p.uid, None); lb.event(f"{p.name} не хватило игр")
            if not lb.hiders() or not lb.seekers():
                lb.start_at = None; lb.state = "waiting"; return
        except BaseException:
            lb.state = "waiting"; raise
        rnd = random.Random()
        spawns = list(MAP["spawns"]); rnd.shuffle(spawns)
        for i, p in enumerate(lb.hiders()):
            p.x, p.y = spawns[i % len(spawns)]; p.pos_lock = now + 2.0
        for p in lb.seekers(): p.x, p.y = MAP["start"]; p.pos_lock = now + 2.0
        for p in lb.players.values():
            p.dx = p.dy = 0.0; p.caught = False; p.clouds = 0; p.breaking = None
            p.helper = False; p.cage = None; p.cage_mode = "timer"; p.lost = 0; p.gun = 0
            p.frozen_until = p.immune_until = 0.0; p.peeked = set(); p.peeking = None
            p.role = "seeker" if p.staff else "hider"
        guns = set(rnd.sample([b["id"] for b in MAP["boxes"]], GUN_GIFTS))      # три подарка с пушкой каждый раунд разные
        lb.boxes = [{"id": b["id"], "x": b["x"], "y": b["y"], "broken": False, "by": None, "start": None, "gun": b["id"] in guns} for b in MAP["boxes"]]
        n_cages = rnd.randint(1, 3)
        lb.cages = [{"id": i + 1, "x": float(x), "y": float(y)} for i, (x, y) in enumerate(rnd.sample(MAP["cage_spots"], n_cages))]
        lb.keys_fly = []; lb.shots = []
        lb.clouds = []
        for i, (x, y) in enumerate(MAP["flakes"][:CLOUDS_ON_MAP]):   # 9 снежинок-облачков на фиксированных местах карты
            lb.clouds.append({"id": i + 1, "x": float(x), "y": float(y)})
        lb.seeker_hp = SEEKER_HP
        lb.state = "playing"; lb.round_start = now; lb.round_end = now + ROUND_SEC; lb.last_step = now; lb.start_at = None
        lb.event("Раунд начался! Искатели ждут 8 секунд")

    def _simulate(self, lb, t, dt):
        solids = self._solids(lb)
        frozen = t < lb.round_start + FREEZE_SEC
        for p in lb.players.values():
            if p.caught: continue
            if p.role == "seeker" and (frozen or t < p.frozen_until): continue
            sp = SEEKER_SPEED if p.role == "seeker" else HIDER_SPEED
            if p.dx or p.dy:
                p.x, p.y = _push_out(p.x + p.dx * sp * dt, p.y + p.dy * sp * dt, solids)
        hiders = [p for p in lb.hiders() if not p.caught]
        if not frozen:
            for s in lb.seekers():
                if t < s.frozen_until: continue          # замороженный искатель не ловит
                for h in hiders:
                    if not h.caught and math.hypot(s.x - h.x, s.y - h.y) <= CATCH_DIST and lb.cages:
                        c = min(lb.cages, key=lambda c: math.hypot(h.x - c["x"], h.y - c["y"]))
                        lost = h.clouds
                        self._cage_in(lb, h, c, t)
                        lb.event(f"{s.name} посадил {h.name} в клетку" + (f", облачка ({lost}) остались в клетке" if lost else ""))
        # клетка-ловушка: прячущийся наступил на неё и пойман
        for h in hiders:
            if h.caught: continue
            for c in lb.cages:
                if math.hypot(h.x - c["x"], h.y - c["y"]) <= CAGE_R:
                    self._cage_in(lb, h, c, t); lb.event(f"{h.name} наступил на клетку и пойман"); break
        # клетки: 5 минут ожидания
        for p in lb.players.values():
            if p.caught and p.cage is not None and p.cage_mode == "timer" and t - p.cage_at >= CAGE_WAIT:
                self._release(lb, p, "отсидел 5 минут")
        for h in lb.hiders():
            if h.caught: continue
            for c in list(lb.clouds):
                if h.clouds + h.lost < MAX_CLOUDS_PER_GAME - WIN_BONUS and math.hypot(h.x - c["x"], h.y - c["y"]) <= CLOUD_PICK:
                    lb.clouds.remove(c); h.clouds += 1
        # подарки
        for b in lb.boxes:
            if b["broken"] or b["by"] is None: continue
            h = lb.players.get(b["by"])
            if not h or h.caught or h.role != "hider" or math.hypot(h.x - b["x"], h.y - b["y"]) > BOX_RANGE + 30:
                if h: h.breaking = None
                b["by"] = None; b["start"] = None; continue
            need = GIFT_GUN_TIME if b["gun"] else GIFT_TIME
            if t - b["start"] >= need:
                b["broken"] = True; b["by"] = None; h.breaking = None
                lb.seeker_hp = max(0, lb.seeker_hp - BOX_DAMAGE)
                extra = ""
                if b["gun"]:
                    h.gun = 1; extra = " В подарке была ледяная пушка!"
                lb.event(f"{h.name} открыл подарок! Искателю −{BOX_DAMAGE} HP (осталось {lb.seeker_hp}).{extra}")
        # заглядывание в подарки
        for s in lb.seekers():
            if not s.peeking: continue
            pid, t0 = s.peeking
            box = next((b for b in lb.boxes if b["id"] == pid), None)
            if not box or box["broken"] or math.hypot(s.x - box["x"], s.y - box["y"]) > BOX_RANGE + 30:
                s.peeking = None; continue
            if t - t0 >= PEEK_TIME: s.peeked.add(pid); s.peeking = None
        # ключи-человечки догоняют искателя
        for k in list(lb.keys_fly):
            s = lb.players.get(k["target"])
            if not s or s.role != "seeker": lb.keys_fly.remove(k); continue
            d = math.hypot(s.x - k["x"], s.y - k["y"])
            if d <= KEY_HIT:
                lb.keys_fly.remove(k)
                if self._freeze(lb, s, KEY_FREEZE, t): lb.event(f"Ключ от {k['by']} заморозил {s.name} на {int(KEY_FREEZE)} с!")
                else: lb.event(f"Ключ от {k['by']} попал в {s.name}, но он ещё не отошёл от заморозки")
            else:
                st = min(d, KEY_SPEED * dt); k["x"] += (s.x - k["x"]) / d * st; k["y"] += (s.y - k["y"]) / d * st
        self._check_end(lb, t)

    def _check_end(self, lb, now):
        if lb.state != "playing": return
        hiders = lb.hiders()
        helpers = [p for p in lb.players.values() if p.helper]
        if lb.seeker_hp <= 0: return self._finish(lb, now, "hiders", "Все подарки открыты: искатель уничтожен")
        if not lb.real_seekers() and not helpers: return self._finish(lb, now, "hiders", "Искатель ушёл")
        if not hiders:
            if helpers: return self._finish(lb, now, "seekers", "Все прячущиеся в клетках или стали помощниками")
            return self._finish(lb, now, "abandoned", "Все прячущиеся вышли")
        if all(h.caught for h in hiders): return self._finish(lb, now, "seekers", "Все прячущиеся сидят в клетках")
        if now >= lb.round_end: return self._finish(lb, now, "hiders", "Время вышло: прячущиеся продержались")

    def _finish(self, lb, now, winner, reason):
        rows = []
        for p in lb.players.values():
            earned = 0
            if p.role == "hider" and not p.staff and winner != "abandoned":
                earned = p.clouds + (WIN_BONUS if winner == "hiders" else 0)
                earned = min(earned, MAX_CLOUDS_PER_GAME)
                if earned > 0:
                    try: self.credit(p.uid, earned)
                    except Exception as e: print(f"[game credit] {p.uid}: {e!r}")
            rows.append({"id": p.uid, "name": p.name, "role": p.role, "caught": p.caught, "clouds": earned})
        lb.result = {"winner": winner, "reason": reason, "players": rows}
        lb.state = "ended"; lb.ended_at = now
        lb.event(reason)

    # ----- что видит игрок -----
    def _state(self, lb, me, now):
        spectator = me.caught
        def sees(x, y, bush_ok=True):
            return spectator or math.hypot(me.x - x, me.y - y) <= VIS_R
        ents = []
        for o in lb.players.values():
            if o.uid == me.uid: continue
            if lb.state == "playing":
                if not spectator:
                    d = math.hypot(me.x - o.x, me.y - o.y)
                    if d > VIS_R: continue
                    if o.role == "hider" and not o.caught and _in_bush(o.x, o.y) and d > BUSH_REVEAL: continue
                sp = (SEEKER_SPEED if o.role == "seeker" else HIDER_SPEED)
                ents.append({"id": o.uid, "name": o.name, "role": o.role, "x": round(o.x, 1), "y": round(o.y, 1),
                             "vx": 0 if o.caught or now < o.frozen_until else round(o.dx * sp, 1), "vy": 0 if o.caught or now < o.frozen_until else round(o.dy * sp, 1), "caught": o.caught,
                             "helper": o.helper, "frozen": round(max(0.0, o.frozen_until - now), 1),
                             "near": bool(o.role == "seeker" and me.role == "hider" and not me.caught and math.hypot(me.x - o.x, me.y - o.y) <= NEON_DIST)})
            else:
                ents.append({"id": o.uid, "name": o.name, "role": o.role})
        out = {"lobby": {"num": lb.num, "state": lb.state, "players": [{"name": o.name, "role": o.role, "me": o.uid == me.uid} for o in lb.players.values()],
                         "max": MAX_PLAYERS, "start_in": round(max(0.0, lb.start_at - now), 1) if lb.start_at else None,
                         "has_seeker": bool(lb.seekers())},
               "me": {"id": me.uid, "role": me.role, "x": round(me.x, 1), "y": round(me.y, 1), "caught": me.caught, "clouds": me.clouds,
                      "helper": me.helper, "cage": me.cage, "cage_mode": me.cage_mode, "gun": me.gun, "keys_on": self.key_use is not None,
                      "frozen": round(max(0.0, me.frozen_until - now), 1), "lost": me.lost,
                      "cage_left": round(max(0.0, CAGE_WAIT - (now - me.cage_at)), 1) if me.caught and me.cage is not None and me.cage_mode == "timer" else None,
                      "peek": ({"id": me.peeking[0], "progress": round(min(1.0, (now - me.peeking[1]) / PEEK_TIME), 2)} if me.peeking else None),
                      "face": [round(me.face[0], 2), round(me.face[1], 2)]},
               "others": ents, "events": lb.events[-6:], "chat": lb.chat[-CHAT_SEND:]}
        if lb.state == "playing":
            out["time_left"] = round(max(0.0, lb.round_end - now), 1)
            out["freeze_left"] = round(max(0.0, lb.round_start + FREEZE_SEC - now), 1)
            out["seeker_hp"] = lb.seeker_hp
            out["boxes"] = [{"id": b["id"], "broken": b["broken"], "by_me": b["by"] == me.uid,
                             "progress": round(min(1.0, max(0.0, now - b["start"]) / (GIFT_GUN_TIME if b["gun"] else GIFT_TIME)), 2) if b["by"] is not None and b["start"] else 0,
                             "gun": (b["gun"] if b["id"] in me.peeked else None)} for b in lb.boxes]
            out["cages"] = [{"id": c["id"], "x": c["x"], "y": c["y"], "inside": [p.name for p in lb.players.values() if p.cage == c["id"]]} for c in lb.cages]
            out["shots"] = [{"id": s["id"], "x1": round(s["x1"], 1), "y1": round(s["y1"], 1), "x2": round(s["x2"], 1), "y2": round(s["y2"], 1), "hit": s["hit"]} for s in lb.shots if now - s["t"] <= SHOT_SHOW and (spectator or math.hypot(me.x - s["x1"], me.y - s["y1"]) <= VIS_R + 200)]
            out["keys_fly"] = [{"id": k["id"], "x": round(k["x"], 1), "y": round(k["y"], 1)} for k in lb.keys_fly if sees(k["x"], k["y"])]
            out["clouds"] = [{"id": c["id"], "x": c["x"], "y": c["y"]} for c in lb.clouds if sees(c["x"], c["y"])]
        if lb.state == "ended": out["result"] = lb.result
        return out
