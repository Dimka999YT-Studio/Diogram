"""Survival Kit DioGPro (@Survival, id 1000032): 2D-выживание, 3 сервера (мира). Мир считается из seed, игроки и могилы хранятся в базе
(миграция 20270102_survival.sql). Всё живое состояние в памяти процесса (1 воркер, как в Space Station). Версия 0.1: ходьба, голод и жажда,
добыча, инвентарь, смерть без возврата на этот сервер, могила (ломается за 5 с, отдаёт 50% вещей)."""
import math, random, secrets, threading, time
from datetime import datetime, timezone
from db import supabase

BOT_ID = 1000032
INVITE_TEXT = ("🏕 Survival Kit DioGPro: 2D-выживание с другими игроками.\n"
               "3 сервера, голод и жажда, ресурсы, смерть без возврата и могила с вещами.\n"
               "Нажми кнопку ниже и выбери сервер.")

# ---------- серверы ----------
SERVERS = {
    1: {"name": "Survival Usually", "hard": False, "seed": 7101},
    2: {"name": "Server 2", "hard": False, "seed": 7202},
    3: {"name": "Hardcore server", "hard": True, "seed": 7303},
}
TILE = 32; W = 75; H = 75; PX = TILE * W      # мир 2400x2400
RADIUS = 10           # радиус игрока
SPEED = 150.0
MAX_DT = 1.0
VIEW = 760            # дальность, в которой сервер отдаёт других игроков
GRAVE_VIEW = 1000
INACTIVE = 30.0       # сек без запросов: игрока убираем из памяти (сохранив)
SAVE_EVERY = 20.0
USE_DIST = 46
USE_CD = 0.6
GRAVE_BREAK = 5.0
GRAVE_DIST = 44
HUNGER_SEC = 1200.0   # за сколько секунд голод 100 -> 0
THIRST_SEC = 900.0
STARVE_DPS = 1.2      # урон в секунду при нуле
REGEN_DPS = 0.5
INV_KINDS = 20
ITEM_CAP = 99
HARD_DRAIN = 1.5
HARD_RESPAWN = 2.0

ITEMS = {
    "wood": {"name": "Дерево", "emoji": "🪵"},
    "stone": {"name": "Камень", "emoji": "🪨"},
    "berries": {"name": "Ягоды", "emoji": "🫐", "food": 12},
    "pulp": {"name": "Мякоть кактуса", "emoji": "🌵", "water": 15, "food": 3},
    "ice": {"name": "Лёд", "emoji": "🧊", "water": 8},
}
# вид объекта -> (предмет, количество, секунд до возрождения, твёрдый, радиус)
KINDS = {
    "tree": ("wood", 2, 120, True, 13), "pine": ("wood", 2, 120, True, 12), "bush": ("berries", 2, 90, False, 12),
    "rock": ("stone", 1, 150, True, 12), "cactus": ("pulp", 1, 90, True, 10), "iceberg": ("ice", 2, 120, True, 12),
}
T_MEADOW, T_FOREST, T_DESERT, T_SNOW, T_ICE, T_WATER = 0, 1, 2, 3, 4, 5

_lock = threading.RLock()
_worlds = {}
_players = {}   # (server, uid) -> dict
_ready = {}


def _h(a, b, c):
    x = (a * 73856093) ^ (b * 19349663) ^ (c * 83492791) & 0xFFFFFFFF
    x &= 0xFFFFFFFF
    x = ((x >> 16) ^ x) * 0x45d9f3b & 0xFFFFFFFF
    x = ((x >> 16) ^ x) * 0x45d9f3b & 0xFFFFFFFF
    x = (x >> 16) ^ x
    return (x & 0xFFFFFF) / float(0x1000000)


def _noise(seed, x, y, scale):
    gx, gy = x / scale, y / scale
    x0, y0 = int(math.floor(gx)), int(math.floor(gy)); fx, fy = gx - x0, gy - y0
    fx = fx * fx * (3 - 2 * fx); fy = fy * fy * (3 - 2 * fy)
    a, b = _h(seed, x0, y0), _h(seed, x0 + 1, y0); c, d = _h(seed, x0, y0 + 1), _h(seed, x0 + 1, y0 + 1)
    return (a * (1 - fx) + b * fx) * (1 - fy) + (c * (1 - fx) + d * fx) * fy


def _build(sid):
    cfg = SERVERS[sid]; seed = cfg["seed"]
    tiles = []
    for ty in range(H):
        row = []
        for tx in range(W):
            t = _noise(seed + 1, tx, ty, 16); m = _noise(seed + 2, tx, ty, 11); wet = _noise(seed + 3, tx, ty, 7)
            if t < 0.36: b = T_ICE if m > 0.6 else T_SNOW
            elif t > 0.66 and m < 0.5: b = T_DESERT
            elif m > 0.55: b = T_FOREST
            else: b = T_MEADOW
            if wet > 0.74 and b != T_DESERT: b = T_WATER
            row.append(b)
        tiles.append(row)
    objs = []; n = 0
    cell = 64
    for cy in range(PX // cell):
        for cx in range(PX // cell):
            r = _h(seed + 9, cx, cy)
            x = cx * cell + 8 + _h(seed + 10, cx, cy) * (cell - 16); y = cy * cell + 8 + _h(seed + 11, cx, cy) * (cell - 16)
            t = tiles[int(y // TILE)][int(x // TILE)]
            kind = None
            if t == T_MEADOW: kind = "tree" if r < 0.06 else "bush" if r < 0.12 else "rock" if r < 0.15 else None
            elif t == T_FOREST: kind = "tree" if r < 0.42 else "bush" if r < 0.5 else "rock" if r < 0.53 else None
            elif t == T_DESERT: kind = "cactus" if r < 0.10 else "rock" if r < 0.14 else None
            elif t == T_SNOW: kind = "pine" if r < 0.10 else "rock" if r < 0.14 else None
            elif t == T_ICE: kind = "iceberg" if r < 0.07 else None
            if kind:
                objs.append({"id": n, "k": kind, "x": round(x, 1), "y": round(y, 1)}); n += 1
    solid = {}
    for o in objs:
        if KINDS[o["k"]][3]: solid.setdefault((int(o["x"] // 128), int(o["y"] // 128)), []).append(o)
    byid = {o["id"]: o for o in objs}
    spawns = [(tx * TILE + TILE / 2, ty * TILE + TILE / 2) for ty in range(H) for tx in range(W) if tiles[ty][tx] == T_MEADOW]
    return {"tiles": tiles, "objs": objs, "byid": byid, "solid": solid, "depleted": {}, "graves": {}, "spawns": spawns or [(PX / 2, PX / 2)], "loaded": False}


def world(sid):
    with _lock:
        w = _worlds.get(sid)
        if not w: w = _worlds[sid] = _build(sid)
        return w


def public_map(sid):
    w = world(sid)
    return {"server": sid, "name": SERVERS[sid]["name"], "hard": SERVERS[sid]["hard"], "tile": TILE, "w": W, "h": H,
            "tiles": ["".join(str(c) for c in row) for row in w["tiles"]], "objs": w["objs"], "items": ITEMS,
            "kinds": {k: {"item": v[0], "r": v[4], "solid": v[3]} for k, v in KINDS.items()}, "speed": SPEED}


def _free(w, x, y):
    if x < RADIUS or y < RADIUS or x > PX - RADIUS or y > PX - RADIUS: return False
    if w["tiles"][int(y // TILE)][int(x // TILE)] == T_WATER: return False
    gx, gy = int(x // 128), int(y // 128)
    for ax in (gx - 1, gx, gx + 1):
        for ay in (gy - 1, gy, gy + 1):
            for o in w["solid"].get((ax, ay), ()):
                if o["id"] in w["depleted"] and w["depleted"][o["id"]] > time.time(): continue
                r = KINDS[o["k"]][4] * 0.8 + RADIUS
                if (o["x"] - x) ** 2 + (o["y"] - y) ** 2 < r * r: return False
    return True


def _path_ok(w, a, b):
    d = math.hypot(b[0] - a[0], b[1] - a[1]); n = max(1, int(d // 8))
    return all(_free(w, a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n) for i in range(1, n + 1))


def _now(): return time.time()


def _row(p):
    return {"server": p["sid"], "user_id": p["uid"], "name": p["name"], "x": round(p["x"], 1), "y": round(p["y"], 1), "hp": round(p["hp"], 1),
            "hunger": round(p["hunger"], 1), "thirst": round(p["thirst"], 1), "inv": p["inv"], "alive": p["alive"],
            "died_at": p.get("died_at"), "updated_at": datetime.now(timezone.utc).isoformat()}


def _save(p, sync=False):
    row = _row(p)
    def go():
        try: supabase.table("surv_players").upsert(row, on_conflict="server,user_id").execute()
        except Exception as e: print(f"[survival] save {e!r}")
    if sync: go()
    else: threading.Thread(target=go, daemon=True).start()


def _load_graves(sid):
    w = world(sid)
    if w["loaded"]: return
    try:
        rows = supabase.table("surv_graves").select("*").eq("server", sid).execute().data or []
        for g in rows: w["graves"][g["id"]] = {"id": g["id"], "x": g["x"], "y": g["y"], "name": g["name"], "at": g["died_at"], "items": g.get("items") or {}}
        w["loaded"] = True
    except Exception as e:
        print(f"[survival] graves {e!r}"); raise


def my_status(uid):
    """server -> alive|dead для серверов, где игрок уже был."""
    out = {}
    try:
        for r in supabase.table("surv_players").select("server,alive").eq("user_id", uid).execute().data or []: out[r["server"]] = "alive" if r["alive"] else "dead"
    except Exception as e:
        print(f"[survival] status {e!r}"); return None
    return out


def servers(uid):
    st = my_status(uid)
    if st is None: return None
    with _lock:
        online = {s: sum(1 for (sid, _u), p in _players.items() if sid == s and p["alive"]) for s in SERVERS}
    return [{"id": s, "name": c["name"], "hard": c["hard"], "online": online[s], "me": st.get(s, "new")} for s, c in SERVERS.items()]


def join(uid, name, sid):
    if sid not in SERVERS: return None, "Такого сервера нет"
    with _lock:
        p = _players.get((sid, uid))
        if p:
            if not p["alive"]: return None, "Ты уже погиб на этом сервере. Выбери другой."
            p["last"] = _now(); p["name"] = name; return True, None
    try:
        _load_graves(sid)
        r = supabase.table("surv_players").select("*").eq("server", sid).eq("user_id", uid).limit(1).execute().data
    except Exception as e:
        print(f"[survival] join {e!r}"); return None, "Игра ещё настраивается. Попробуй позже."
    w = world(sid)
    if r and not r[0]["alive"]: return None, "Ты уже погиб на этом сервере. Выбери другой."
    if r:
        d = r[0]; p = {"x": d["x"], "y": d["y"], "hp": d["hp"], "hunger": d["hunger"], "thirst": d["thirst"], "inv": d["inv"] or {}}
    else:
        sx, sy = random.choice(w["spawns"]); p = {"x": sx, "y": sy, "hp": 100.0, "hunger": 100.0, "thirst": 100.0, "inv": {}}
        for _ in range(30):
            if _free(w, sx, sy): break
            sx, sy = random.choice(w["spawns"])
        p["x"], p["y"] = sx, sy
    p.update({"sid": sid, "uid": uid, "name": name, "alive": True, "last": _now(), "adv": _now(), "saved": _now(), "use_at": 0.0, "brk": None, "brk_t": 0.0})
    with _lock: _players[(sid, uid)] = p
    if not r: _save(p)
    return True, None


def _cur(uid):
    with _lock:
        for (sid, u), p in _players.items():
            if u == uid: return p
    return None


def leave(uid):
    with _lock:
        for k in [k for k in _players if k[1] == uid]:
            p = _players.pop(k)
            if p["alive"]: _save(p)


def _add(p, item, n):
    inv = p["inv"]
    if item not in inv and len(inv) >= INV_KINDS: return 0
    have = inv.get(item, 0); put = max(0, min(n, ITEM_CAP - have))
    if put: inv[item] = have + put
    return put


def _die(p, now):
    w = world(p["sid"]); p["alive"] = False; p["hp"] = 0; p["died_at"] = datetime.now(timezone.utc).isoformat()
    items = {k: v for k, v in p["inv"].items() if v > 0}; p["inv"] = {}
    g = {"server": p["sid"], "x": round(p["x"], 1), "y": round(p["y"], 1), "name": p["name"], "died_at": p["died_at"], "items": items}
    gid = None
    try:
        r = supabase.table("surv_graves").insert(g).execute().data
        gid = r[0]["id"] if r else None
    except Exception as e: print(f"[survival] grave {e!r}")
    if gid is None: gid = -int(now * 1000) % 10**9   # могила хотя бы в памяти
    w["graves"][gid] = {"id": gid, "x": g["x"], "y": g["y"], "name": g["name"], "at": g["died_at"], "items": items}
    _save(p, sync=True)


def _vitals(p, dt, now):
    hard = SERVERS[p["sid"]]["hard"]; k = HARD_DRAIN if hard else 1.0
    tile = world(p["sid"])["tiles"][int(p["y"] // TILE)][int(p["x"] // TILE)]
    hk = k * (1.3 if tile in (T_SNOW, T_ICE) else 1.0); tk = k * (1.5 if tile == T_DESERT else 1.0)
    p["hunger"] = max(0.0, p["hunger"] - 100.0 / HUNGER_SEC * dt * hk)
    p["thirst"] = max(0.0, p["thirst"] - 100.0 / THIRST_SEC * dt * tk)
    if p["hunger"] <= 0 or p["thirst"] <= 0: p["hp"] -= STARVE_DPS * dt * (2 if p["hunger"] <= 0 and p["thirst"] <= 0 else 1)
    elif p["hunger"] > 50 and p["thirst"] > 50: p["hp"] = min(100.0, p["hp"] + REGEN_DPS * dt)
    if p["hp"] <= 0: _die(p, now)


def _gc(now):
    with _lock:
        for k in [k for k, p in _players.items() if now - p["last"] > INACTIVE]:
            p = _players.pop(k)
            if p["alive"]: _save(p)


def tick(uid, dx, dy, cx, cy, brk):
    p = _cur(uid)
    if not p: return None, "not_in_game"
    now = _now(); _gc(now)
    if not p["alive"]: return {"alive": False, "server": p["sid"]}, None
    w = world(p["sid"]); dt = min(max(now - p["adv"], 0.0), MAX_DT); p["adv"] = now; p["last"] = now
    mag = math.hypot(dx, dy)
    if mag > 0.01:
        dx, dy = dx / max(1.0, mag), dy / max(1.0, mag)
        nx, ny = p["x"] + dx * SPEED * dt, p["y"] + dy * SPEED * dt
        if cx is not None and cy is not None and math.hypot(cx - p["x"], cy - p["y"]) <= SPEED * 1.35 * max(dt, 0.05) + 30 and _free(w, cx, cy) \
                and (_path_ok(w, (p["x"], p["y"]), (cx, cy)) or _path_ok(w, (p["x"], p["y"]), (cx, p["y"])) and _path_ok(w, (cx, p["y"]), (cx, cy))
                     or _path_ok(w, (p["x"], p["y"]), (p["x"], cy)) and _path_ok(w, (p["x"], cy), (cx, cy))):
            p["x"], p["y"] = cx, cy
        else:
            if _free(w, nx, ny): p["x"], p["y"] = nx, ny
            elif _free(w, nx, p["y"]): p["x"] = nx
            elif _free(w, p["x"], ny): p["y"] = ny
    _vitals(p, dt, now)
    if not p["alive"]: return {"alive": False, "server": p["sid"], "died": True}, None
    # могила
    near = None
    for g in w["graves"].values():
        if math.hypot(g["x"] - p["x"], g["y"] - p["y"]) <= GRAVE_DIST: near = g; break
    loot = None
    if brk and near:
        if p["brk"] != near["id"]: p["brk"] = near["id"]; p["brk_t"] = 0.0
        p["brk_t"] += dt
        if p["brk_t"] >= GRAVE_BREAK: loot = _break(p, w, near)
    else: p["brk"] = None; p["brk_t"] = 0.0
    if now - p["saved"] > SAVE_EVERY: p["saved"] = now; _save(p)
    return _state(p, w, now, near, loot), None


def _break(p, w, g):
    w["graves"].pop(g["id"], None); p["brk"] = None; p["brk_t"] = 0.0
    got = {}; lost = 0
    for item, n in (g.get("items") or {}).items():
        keep = n // 2 + (1 if n % 2 and secrets.randbelow(2) else 0)
        put = _add(p, item, keep)
        if put: got[item] = put
        lost += n - put
    def rm():
        try:
            if g["id"] > 0: supabase.table("surv_graves").delete().eq("id", g["id"]).execute()
        except Exception as e: print(f"[survival] grave del {e!r}")
    threading.Thread(target=rm, daemon=True).start()
    return {"name": g["name"], "got": got}


def _state(p, w, now, near, loot=None):
    others = []
    with _lock:
        for (sid, u), o in _players.items():
            if sid == p["sid"] and u != p["uid"] and o["alive"] and math.hypot(o["x"] - p["x"], o["y"] - p["y"]) <= VIEW:
                others.append({"id": u, "name": o["name"], "x": round(o["x"], 1), "y": round(o["y"], 1)})
    graves = [{"id": g["id"], "x": g["x"], "y": g["y"], "name": g["name"], "at": g["at"]} for g in w["graves"].values() if math.hypot(g["x"] - p["x"], g["y"] - p["y"]) <= GRAVE_VIEW]
    dep = [i for i, t in w["depleted"].items() if t > now]
    return {"alive": True, "server": p["sid"], "me": {"x": round(p["x"], 1), "y": round(p["y"], 1), "hp": round(p["hp"], 1), "hunger": round(p["hunger"], 1), "thirst": round(p["thirst"], 1), "inv": p["inv"]},
            "players": others, "graves": graves, "depleted": dep, "brk": round(p["brk_t"] / GRAVE_BREAK, 2) if p["brk"] else 0, "near_grave": bool(near), "loot": loot, "hard": SERVERS[p["sid"]]["hard"]}


def use(uid):
    """Действие рядом: выпить у воды или собрать ближайший ресурс."""
    p = _cur(uid)
    if not p or not p["alive"]: return None, "Ты не в игре"
    now = _now()
    if now - p["use_at"] < USE_CD: return None, "Подожди секунду"
    p["use_at"] = now; w = world(p["sid"])
    best = None; bd = USE_DIST + 1
    for o in w["objs"]:
        if abs(o["x"] - p["x"]) > USE_DIST or abs(o["y"] - p["y"]) > USE_DIST: continue
        if w["depleted"].get(o["id"], 0) > now: continue
        d = math.hypot(o["x"] - p["x"], o["y"] - p["y"])
        if d < bd: best, bd = o, d
    if best:
        item, n, resp, _s, _r = KINDS[best["k"]]
        put = _add(p, item, n)
        if not put: return None, "Инвентарь полон"
        w["depleted"][best["id"]] = now + resp * (HARD_RESPAWN if SERVERS[p["sid"]]["hard"] else 1.0)
        return {"got": {item: put}}, None
    tx, ty = int(p["x"] // TILE), int(p["y"] // TILE)
    for ax in range(tx - 2, tx + 3):
        for ay in range(ty - 2, ty + 3):
            if 0 <= ax < W and 0 <= ay < H and w["tiles"][ay][ax] == T_WATER and math.hypot(ax * TILE + TILE / 2 - p["x"], ay * TILE + TILE / 2 - p["y"]) <= TILE * 1.6 + RADIUS:
                if p["thirst"] >= 99: return None, "Ты не хочешь пить"
                p["thirst"] = min(100.0, p["thirst"] + 30); return {"drank": 30}, None
    return None, "Рядом ничего нет"


def eat(uid, item):
    p = _cur(uid)
    if not p or not p["alive"]: return None, "Ты не в игре"
    it = ITEMS.get(item)
    if not it or not (it.get("food") or it.get("water")) or p["inv"].get(item, 0) < 1: return None, "Это нельзя съесть"
    p["inv"][item] -= 1
    if p["inv"][item] <= 0: del p["inv"][item]
    p["hunger"] = min(100.0, p["hunger"] + it.get("food", 0)); p["thirst"] = min(100.0, p["thirst"] + it.get("water", 0))
    return {"ok": True}, None
