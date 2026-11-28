"""Нові вхідні в особисті на акаунті розсилки → сповіщення власнику. Ліду НІЧОГО не пишемо.
Крон кожні 5 хв (під session.lock — одна сесія за раз). Стан leads_seen.json: user_id → коли
побачили; пишеться після КОЖНОГО ліда. Один «битий» діалог не зупиняє обробку решти.
--seed лише запам'ятовує наявні діалоги (обов'язково один раз перед кроном). --dry нічого не шле."""
import os, sys, json, time, asyncio
from telethon.errors import RPCError
from telethon.tl.types import User
import common as k

SEED = "--seed" in sys.argv
DRY = "--dry" in sys.argv
STATE = os.path.join(k.BASE_DIR, "leads_seen.json")


async def handle(cl, seen: dict, save=lambda: None) -> list:
    """Оновлює seen, повертає тексти сповіщень власнику. Ліду не шле нічого."""
    new = []
    async for dl in cl.iter_dialogs():
        e = dl.entity
        if not isinstance(e, User) or e.bot or e.is_self or e.id == k.OWNER or str(e.id) in seen:
            continue
        try:
            msgs = await cl.get_messages(e, limit=30)
        except RPCError as err:
            print(f"пропускаю діалог {e.id}: {type(err).__name__}")
            continue
        if not msgs:
            continue
        first = msgs[-1]
        seen[str(e.id)] = {"t": time.time(), "name": f"{e.first_name or ''} {e.last_name or ''}".strip(),
                           "user": e.username, "our_first": bool(first.out)}
        if SEED or first.out:
            continue  # старий діалог або ми написали першими — не лід
        text = (first.message or "[медіа]").replace("\n", " ")[:120]
        tag = "вже відповіли" if any(m.out for m in msgs) else "чекає твоєї відповіді"
        save()  # до сповіщення: якщо далі щось впаде, лід не задублюється
        who = f"{seen[str(e.id)]['name']} @{e.username}" if e.username else f"{seen[str(e.id)]['name']} (id {e.id})"
        new.append(f"🔔 Новий лід на {k.BRAND}: {who}\n«{text}»\n{tag}")
    return new


COMMANDS = {"статус": "status", "status": "status", "стат": "status", "cnfnec": "status",
            "пауза": "pause", "pause": "pause", "стоп": "pause", "stop": "pause",
            "продовжити": "resume", "продолжить": "resume", "resume": "resume", "поновити": "resume"}


async def owner_commands(cl) -> int:
    """Непрочитані команди власника в особистих акаунту: статус / пауза / продовжити. Повертає, скільки виконано."""
    done = 0
    async for dl in cl.iter_dialogs(limit=40):
        e = dl.entity
        if not isinstance(e, User) or e.id != k.OWNER or not dl.unread_count:
            continue
        # лише непрочитані: після команди акаунт міг сам написати власнику (🚀, тривога) — вони не мають її витіснити
        msgs = await cl.get_messages(e, limit=10, min_id=dl.dialog.read_inbox_max_id)
        for m in reversed(msgs):   # від старішого до новішого: «пауза», потім «статус» — статус уже з паузою
            if m.out:
                continue
            cmd = COMMANDS.get("".join(ch for ch in (m.message or "").lower() if ch.isalpha()))
            if not cmd or DRY:
                continue
            if cmd == "pause":
                open(k.PAUSE, "w").write(time.strftime("%Y-%m-%d %H:%M"))
                reply = f"⏸ {k.label()}: розсилку поставлено на паузу. Увімкнути — напиши «продовжити»."
            elif cmd == "resume":
                if os.path.exists(k.PAUSE):
                    os.remove(k.PAUSE)
                reply = f"▶️ {k.label()}: розсилка знову працює, наступна — {k.next_post()}."
            else:
                reply = k.status_text()
            await cl.send_message(e, reply)
            done += 1
        if not DRY:
            await cl.send_read_acknowledge(e)
    return done


async def main():
    if k.broadcast_running():
        print("іде прогін розсилки — пропускаю цей раз")
        return
    try:
        seen = json.load(open(STATE))
    except Exception:
        seen = {}
    if not os.path.exists(STATE) and not SEED:
        print("нема leads_seen.json — спершу запусти з --seed")
        return
    cl, cp = k.client("lr")
    await cl.connect()
    try:
        me = await cl.get_me()
        if k.OWNER and me.id == k.OWNER:
            print("OWNER_ID = id цього акаунта: сповіщення падали б у «Збережені» і йшли б у групи. Виправ .env.")
            return
        if k.OWNER and not SEED:
            try:
                n = await owner_commands(cl)
                if n:
                    print(f"виконано команд власника: {n}")
            except Exception as err:   # команда не має зупиняти сповіщення про лідів
                print(f"команди власника: {type(err).__name__}: {err}")
        try:
            new = await handle(cl, seen, save=lambda: k.save_json(STATE, seen))
        finally:
            k.save_json(STATE, seen)
        for n in new:
            print(n.replace("\n", " | "))
            if not DRY and k.OWNER:
                try:
                    await k.send_owner(cl, n)
                except Exception as err:
                    print(f"сповіщення власнику не дійшло: {type(err).__name__}: {err}")
                await asyncio.sleep(1)
        if SEED:
            print(f"запам'ятовано {len(seen)} діалогів")
    finally:
        await cl.disconnect()
        k.cleanup(cp)


if __name__ == "__main__":
    asyncio.run(main())
