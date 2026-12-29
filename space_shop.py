"""Магазин Diogram Space Station (0.8, миграция 20261229_space_shop.sql): галстуки 👔 (награда за матч), звёзды ⭐ (выдаёт только owner),
наборы со своей валютой, предметы внешнего вида. Каталог лежит здесь, в базе кошельки, владение и надетое.
Без миграции магазин отвечает ошибкой, сама игра работает, предметы просто не показываются."""
import secrets, threading

from db import supabase

STAFF = ("owner", "developer", "moderator")
SLOTS = ("hat", "pet", "suit", "visor", "badge", "face", "neck")
SLOT_NAMES = {"hat": "Головные уборы", "pet": "Питомцы", "suit": "Костюмы", "visor": "Очки и визоры", "badge": "Бейджики", "face": "Лицо", "neck": "Галстуки"}

TIES_MIN, TIES_MAX = 10, 100          # галстуки за матч (случайно, решение владельца)
UNITS_MIN, UNITS_MAX = 20, 60         # единицы активного набора за матч (моё допущение, меняется здесь)
MIN_MATCH_SEC = 45                    # матч короче этого ничего не даёт

# Наборы: price_ties = цена открытия (без случайности), shop = виден ли в магазине (zeca только у персонала).
SETS = {
    "1": {"name": "Набор «1»", "currency": "единицы", "price_ties": 1000, "shop": True},
    "zeca": {"name": "zeca secret", "currency": "снежинки", "price_ties": 0, "shop": False},
}

# key: (название, слот, набор или None, цена; валюта = у набора). Бесплатные: набор None и цена 0.
ITEMS = {
    "cap":          ("Кепка с логотипом Diogram", "hat", None, 0),
    "office":       ("Офисный костюм", "suit", None, 0),
    # набор «1» (единицы)
    "bread":        ("Питомец Хлебушек", "pet", "1", 250),
    "topper":       ("Чёрный цилиндр", "hat", "1", 250),
    "new_badge":    ("Бейджик «🆕 new»", "badge", "1", 100),
    "snowball":     ("Питомец Снежок", "pet", "1", 100),
    "black_jacket": ("Чёрная куртка", "suit", "1", 200),
    "blood_badge":  ("Бейджик с кровью", "badge", "1", 600),
    "tie_suit":     ("Галстук к костюму", "neck", "1", 100),
    "santa":        ("Новогодний красный колпак", "hat", "1", 100),
    "cloud_visor":  ("Визор «Облачко»", "visor", "1", 100),
    "ball":         ("Питомец Шарик", "pet", "1", 100),
    # набор «zeca secret» (снежинки, есть у персонала, в магазине не продаётся; цены без указания владельца взяты 100)
    "kitten":       ("Питомец Котёнок", "pet", "zeca", 300),
    "rainbow_suit": ("Радужный костюм президента", "suit", "zeca", 300),
    "flame":        ("Питомец Радужный огонёк", "pet", "zeca", 300),
    "pc":           ("Питомец Игровой ПК", "pet", "zeca", 100),
    "blood_drop":   ("Капля крови на лице", "face", "zeca", 500),
    "nothing_badge": ("Бейджик «ничего»", "badge", "zeca", 100),
    "rainbow_badge": ("Радужный бейджик", "badge", "zeca", 100),
    "tree_badge":   ("Бейджик с ёлкой", "badge", "zeca", 100),
    "metal_glasses": ("Очки металлические", "visor", "zeca", 100),
    "potter_glasses": ("Очки как у Гарри Поттера", "visor", "zeca", 100),
}
for _k, (_n, _slot, _set, _price) in ITEMS.items():
    assert _slot in SLOTS and (_set is None or _set in SETS)


def is_staff(role): return (role or "user") in STAFF


def catalog():
    items = [{"key": k, "name": n, "slot": s, "set": st, "price": p} for k, (n, s, st, p) in ITEMS.items()]
    sets = {k: {"name": v["name"], "currency": v["currency"], "price_ties": v["price_ties"], "shop": v["shop"]} for k, v in SETS.items()}
    return {"items": items, "sets": sets, "slots": [{"slot": s, "name": SLOT_NAMES[s]} for s in SLOTS]}


def _rpc(name, args):
    r = supabase.rpc(name, args).execute().data
    return (r[0] if isinstance(r, list) and r else r) or {}


def state(uid, role):
    """Кошелёк, открытые наборы, свои предметы и надетое."""
    uid = int(uid)
    w = (supabase.table("space_wallet").select("*").eq("user_id", uid).limit(1).execute().data or [{}])[0]
    sets = supabase.table("space_set_owned").select("set_key,units").eq("user_id", uid).execute().data or []
    owned = {r["item_key"] for r in (supabase.table("space_owned").select("item_key").eq("user_id", uid).execute().data or [])}
    eq = {r["slot"]: r["item_key"] for r in (supabase.table("space_equipped").select("slot,item_key").eq("user_id", uid).execute().data or [])}
    staff = is_staff(role)
    set_units = {r["set_key"]: int(r["units"]) for r in sets}
    if staff:
        for k, (_n, _s, st, _p) in ITEMS.items():
            if st == "zeca": owned.add(k)
        set_units.setdefault("zeca", 0)
    for k, (_n, _s, st, p) in ITEMS.items():
        if st is None and p == 0: owned.add(k)
    eq = {s: k for s, k in eq.items() if k in owned and ITEMS.get(k, (0, None))[1] == s}
    return {"ties": int(w.get("ties") or 0), "stars": int(w.get("stars") or 0), "active_set": w.get("active_set"),
            "sets": set_units, "owned": sorted(owned), "equipped": eq, "staff": staff}


def loadout(uid, role):
    """Надетое для показа другим игрокам (только действительно доступное). Сбой или нет миграции: пусто."""
    try: return state(uid, role)["equipped"]
    except Exception as e:
        print(f"[space_shop] надетое не прочиталось (uid {uid}): {e!r}")
        return {}


def buy(uid, role, key):
    if key not in ITEMS: return None, "Такого предмета нет"
    name, slot, st, price = ITEMS[key]
    if st is None: return None, "Этот предмет и так твой"
    if st == "zeca": return None, "Предмет недоступен в магазине"
    sp = state(uid, role)
    if st not in sp["sets"]: return None, "Сначала открой набор «%s»" % SETS[st]["name"]
    r = _rpc("space_buy_item", {"p_user": int(uid), "p_item": key, "p_cur": "units", "p_set": st, "p_price": int(price)})
    if not r.get("ok"):
        return None, {"owned": "Уже куплено", "funds": "Не хватает «%s»" % SETS[st]["currency"], "noset": "Набор не открыт"}.get(r.get("error"), "Не удалось купить")
    return state(uid, role), None


def open_set(uid, role, key):
    s = SETS.get(key)
    if not s or not s["shop"]: return None, "Такого набора нет"
    r = _rpc("space_open_set", {"p_user": int(uid), "p_set": key, "p_price": int(s["price_ties"])})
    if not r.get("ok"):
        return None, {"owned": "Набор уже открыт", "funds": "Не хватает галстуков: нужно %d 👔" % s["price_ties"]}.get(r.get("error"), "Не удалось открыть набор")
    return state(uid, role), None


def set_active(uid, role, key):
    if key is not None and (key not in SETS or not SETS[key]["shop"]): return None, "Такого набора нет"
    r = _rpc("space_set_active", {"p_user": int(uid), "p_set": key})
    if not r.get("ok"): return None, "Набор не открыт"
    return state(uid, role), None


def equip(uid, role, slot, key):
    """key = None снимает предмет из слота."""
    if slot not in SLOTS: return None, "Такого слота нет"
    if key is None:
        supabase.table("space_equipped").delete().eq("user_id", int(uid)).eq("slot", slot).execute()
        return state(uid, role), None
    if key not in ITEMS or ITEMS[key][1] != slot: return None, "Предмет не подходит к слоту"
    sp = state(uid, role)
    if key not in sp["owned"]: return None, "Этот предмет не куплен"
    supabase.table("space_equipped").upsert({"user_id": int(uid), "slot": slot, "item_key": key}, on_conflict="user_id,slot").execute()
    return state(uid, role), None


def grant(uid, ties, stars):
    r = _rpc("space_grant", {"p_user": int(uid), "p_ties": int(ties), "p_stars": int(stars)})
    if not r.get("ok"): return None, "Нельзя уйти в минус"
    return {"ties": r.get("ties"), "stars": r.get("stars")}, None


def roll_reward():
    return TIES_MIN + secrets.randbelow(TIES_MAX - TIES_MIN + 1), UNITS_MIN + secrets.randbelow(UNITS_MAX - UNITS_MIN + 1)


def _credit(uid, ties, units):
    try: supabase.rpc("space_reward", {"p_user": int(uid), "p_ties": int(ties), "p_units": int(units)}).execute()
    except Exception as e: print(f"[space_shop] награда не начислена (uid {uid}, {ties} 👔): {e!r}")


def credit_async(rows):
    """rows: [(uid, ties, units)]. Фоном, чтобы не держать ответ игры."""
    if not rows: return
    def run():
        for uid, ties, units in rows: _credit(uid, ties, units)
    threading.Thread(target=run, daemon=True).start()
