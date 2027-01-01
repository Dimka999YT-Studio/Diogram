"""Exchange (@Exchange, id 1000031): обмен услугами между людьми за Di. Миграций нет.
Услуги: улучшение чужого подарка до NFT (+50% к цене), передача своего подарка (295 Di), подписка PDG в подарок (+10%).
Комиссия зачисляется на баланс аккаунта Exchange. Обоим участникам приходит сообщение от @Exchange в личку."""
import os
from db import (supabase, save_message, get_user_by_id, get_user_by_username, spend_balance, add_balance, activate_premium)
import gifts

BOT_ID = int(os.environ.get("EXCHANGE_USER_ID") or 1000031)
NFT_MARKUP = 50        # процентов сверху к цене превращения
PDG_MARKUP = 10        # процентов сверху к цене PDG
TRANSFER_FEE = 295     # Di за передачу одного подарка
INVITE_TEXT = ("🔁 Exchange: обмен услугами между людьми.\n"
               "• Улучшить подарок друга до NFT (+50% к цене)\n"
               "• Передать свой подарок другому (295 Di)\n"
               "• Купить PDG другу (+10%)\n"
               "Нажми кнопку ниже и укажи ID или @юзернейм.")


def _mark(price, pct): return int(price) + -(-int(price) * pct // 100)


def find_user(q):
    """Человек по ID или @юзернейму; забаненных и ботов не отдаём."""
    q = (q or "").strip().lstrip("@")
    if not q: return None
    u = get_user_by_id(int(q)) if q.isdigit() and len(q) <= 12 else get_user_by_username(q)
    if not u or u.get("banned") or u["id"] == BOT_ID: return None
    from gold import BOT_IDS
    if u["id"] in BOT_IDS: return None
    return u


def _who(u): return {"id": u["id"], "first_name": u.get("first_name"), "username": u.get("username")}


def _name(u): return (u.get("first_name") or u.get("username") or f"ID {u['id']}") + (f" (@{u['username']})" if u.get("username") else "")


def notify(uid, text):
    """Сообщение от Exchange в личку; любой сбой только в лог."""
    try:
        a, b = sorted([uid, BOT_ID])
        r = supabase.table("chats").select("id").eq("user1_id", a).eq("user2_id", b).limit(1).execute().data
        cid = r[0]["id"] if r else (supabase.table("chats").insert({"user1_id": a, "user2_id": b}).execute().data or [{}])[0].get("id")
        if cid: save_message(cid, BOT_ID, text, "text")
    except Exception as e:
        print(f"[exchange] notify {e!r}")


def pdg_items(shop_items):
    return [{"id": k, "name": v["name"], "price": v["price"], "total": _mark(v["price"], PDG_MARKUP)} for k, v in shop_items.items() if v["category"] == "pdg"]


def nft_options(target_id):
    """Открытые для превращения подарки человека (видимые, ещё не NFT) с ценой для покупателя."""
    rows = supabase.table("user_gifts").select("*").eq("recipient_id", target_id).eq("hidden", False).is_("nft_no", "null").order("id", desc=True).limit(200).execute().data or []
    out = []; counts = {}
    for r in rows:
        k = r["gift_key"]
        if k not in gifts.NFT or not gifts.nft_is_open(k): continue
        if k not in counts: counts[k] = gifts.nft_count(k) if gifts.NFT[k].get("by_order") else None
        p = gifts.next_nft_price(k, r.get("series_no"), counts[k])
        if p: out.append({"id": r["id"], "key": k, "name": gifts.GIFTS[k]["name"], "emoji": gifts.GIFTS[k]["emoji"], "series_no": r.get("series_no"), "price": p, "total": _mark(p, NFT_MARKUP)})
    return out


def buy_nft(buyer, target, gift_id, expect_total):
    if target["id"] == buyer["id"]: return None, "Свой подарок улучшай в профиле, без наценки"
    opt = next((o for o in nft_options(target["id"]) if o["id"] == gift_id), None)
    if not opt: return None, "Подарок не найден или его нельзя улучшить"
    if expect_total is not None and int(expect_total) != opt["total"]: return None, f"Цена изменилась: теперь {opt['total']} Di. Обнови."
    res, err = gifts.make_nft(target, gift_id, opt["price"], payer=buyer, markup=NFT_MARKUP)
    if err: return None, err
    fee = opt["total"] - opt["price"]
    if fee > 0 and not add_balance(BOT_ID, fee, f"Комиссия Exchange: NFT для ID {target['id']}"): print(f"[exchange] !!! комиссия не зачислена {fee}")
    nm = f"«{opt['name']}»" + (f" №{opt['series_no']}" if opt.get("series_no") else "")
    notify(buyer["id"], f"✅ Готово: {nm} у {_name(target)} стал NFT #{res.get('nft_no')}. Списано {opt['total']} Di (с комиссией {fee} Di).")
    notify(target["id"], f"🎁 {_name(buyer)} улучшил твой подарок {nm} до NFT #{res.get('nft_no')}. Посмотри в профиле.")
    return {"total": opt["total"]}, None


def buy_pdg(buyer, target, item_id, shop_items):
    item = shop_items.get(item_id)
    if not item or item["category"] != "pdg": return None, "Такого PDG нет"
    if target["id"] == buyer["id"]: return None, "Себе PDG покупай в магазине, без наценки"
    total = _mark(item["price"], PDG_MARKUP)
    ok, err = spend_balance(buyer["id"], total, f"Exchange: {item['name']} для ID {target['id']}")
    if not ok: return None, err or "Недостаточно Di"
    try:
        ok, err = activate_premium(target["id"], item["days"], 0, f"Exchange: {item['name']} от ID {buyer['id']}")
        if not ok: raise RuntimeError(err)
    except Exception as e:
        print(f"[exchange] pdg {e!r}")
        if not add_balance(buyer["id"], total, "Возврат: PDG не выдан"): print(f"[exchange] !!! возврат Di не прошёл: {buyer['id']} {total}")
        return None, "Не удалось выдать PDG. Di возвращены."
    fee = total - int(item["price"])
    if fee > 0 and not add_balance(BOT_ID, fee, f"Комиссия Exchange: PDG для ID {target['id']}"): print(f"[exchange] !!! комиссия не зачислена {fee}")
    notify(buyer["id"], f"✅ {item['name']} выдан: {_name(target)}. Списано {total} Di (с комиссией {fee} Di).")
    notify(target["id"], f"👑 {_name(buyer)} подарил тебе {item['name']}.")
    return {"total": total}, None


def transfer(owner, gift_id, target):
    if target["id"] == owner["id"]: return None, "Нельзя передать подарок себе"
    r = supabase.table("user_gifts").select("*").eq("id", gift_id).eq("recipient_id", owner["id"]).limit(1).execute().data
    if not r: return None, "Подарок не найден"
    g = gifts.GIFTS.get(r[0]["gift_key"]) or {"name": "Подарок"}
    ok, err = spend_balance(owner["id"], TRANSFER_FEE, f"Exchange: передача подарка «{g['name']}» → ID {target['id']}")
    if not ok: return None, err or "Недостаточно Di"
    moved = None
    try:
        moved = supabase.table("user_gifts").update({"recipient_id": target["id"], "hidden": False}).eq("id", gift_id).eq("recipient_id", owner["id"]).execute().data
    except Exception as e:
        print(f"[exchange] transfer {e!r}")
    if not moved:
        if not add_balance(owner["id"], TRANSFER_FEE, "Возврат: подарок не передан"): print(f"[exchange] !!! возврат Di не прошёл: {owner['id']}")
        return None, "Не удалось передать подарок. Di возвращены."
    if not add_balance(BOT_ID, TRANSFER_FEE, f"Комиссия Exchange: передача подарка ID {gift_id}"): print(f"[exchange] !!! комиссия не зачислена {TRANSFER_FEE}")
    nm = f"«{g['name']}»" + (f" №{r[0]['series_no']}" if r[0].get("series_no") else "")
    notify(owner["id"], f"✅ Подарок {nm} передан: {_name(target)}. Списано {TRANSFER_FEE} Di.")
    notify(target["id"], f"🎁 {_name(owner)} передал тебе подарок {nm}. Он в твоём профиле.")
    return {"total": TRANSFER_FEE}, None
