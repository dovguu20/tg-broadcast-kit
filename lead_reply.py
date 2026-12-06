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
CMDS_ONLY = "--commands" in sys.argv   # під час вступу в групи (крон setup.sh): лише команди власника, лідів ще не рахуємо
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


# Слово власника (лише літери, без регістру) → що відповісти. cnfnec / fyfkbp / fyfksp — те саме в англійській розкладці.
COMMANDS = {**dict.fromkeys(("аналіз", "анализ", "аналiз", "analiz", "analysis", "fyfkbp", "fyfksp", "звіт", "отчет", "отчёт",
                             "статус", "status", "стат", "cnfnec"), k.PARTS),
            **dict.fromkeys(("групи", "группы", "групы", "groups", "вступ"), ("groups",)),
            **dict.fromkeys(("розсилка", "рассылка", "розсилки", "рассылки", "broadcast"), ("broadcast", "schedule")),
            **dict.fromkeys(("розклад", "расписание", "schedule", "крон", "cron"), ("schedule",)),
            **dict.fromkeys(("команди", "команды", "допомога", "помощь", "help", "меню"), "help"),
            **dict.fromkeys(("пауза", "pause", "стоп", "stop"), "pause"),
            **dict.fromkeys(("продовжити", "продолжить", "resume", "поновити"), "resume")}
ADD_WORDS = ("додати", "добавить", "додать", "add", "ljlfnb")   # ljlfnb — «додати» в англійській розкладці
CANCEL_WORDS = ("скасувати", "отмена", "отменить", "відміна", "cancel")
ADDING = os.path.join(k.BASE_DIR, "adding")   # є файл (свіжий) — чекаємо від власника теги груп після «додати»
ADD_WAIT = 3600


def reply_to(text: str):
    """Відповідь на повідомлення власника або None, якщо це не команда."""
    parts = text.strip().split(None, 1)   # «додати @a @b» або «додати» і теги в наступному рядку
    first, rest = (parts + ["", ""])[:2]
    word = "".join(ch for ch in first.lower() if ch.isalpha())
    waiting = os.path.exists(ADDING) and time.time() - os.path.getmtime(ADDING) < ADD_WAIT
    if word in ADD_WORDS:
        if rest.strip():
            return add_reply(rest)
        open(ADDING, "w").close()
        return ("Чекаю теги груп. Кинь їх одним повідомленням — у стовпчик, через кому чи пробіл, "
                "можна посиланнями t.me/…\nПриклад:\n@group_one\n@group_two\n\nПередумав — напиши «скасувати».")
    if waiting and k.parse_tags(text)[0]:   # теги раніше за команди: «@stop» у списку груп — не «пауза»
        return add_reply(text)
    cmd = COMMANDS.get("".join(ch for ch in text.lower() if ch.isalpha()))
    if cmd:
        return run_command(cmd)
    if waiting and word in CANCEL_WORDS:
        os.remove(ADDING)
        return "Добре, нічого не додаю."
    if waiting:
        return add_reply(text)
    return None


def add_reply(text: str) -> str:
    tags, bad = k.parse_tags(text)
    if not tags:
        open(ADDING, "w").close()   # «додати групи» без тегів — теж чекаємо теги наступним повідомленням
        return ("Не бачу тегів груп. Потрібні публічні групи: @назва (з @) або посилання t.me/назва. "
                "Надішли ще раз або напиши «скасувати».")
    try:
        os.remove(ADDING)
    except FileNotFoundError:
        pass
    out = k.add_groups(tags)
    if bad:
        out += "\nНе підійшли (приватне посилання чи не тег): " + ", ".join(bad[:20])
    return out


def run_command(cmd) -> str:
    """Виконати команду власника; пауза / продовжити — для ВСІХ акаунтів сервера (учень думає про розсилку як про одну)."""
    if cmd == "help":
        return k.HELP
    if cmd == "pause":
        for d in k.account_dirs():
            with open(os.path.join(d, "paused"), "w") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M"))
        return "⏸ Розсилку поставлено на паузу на всіх акаунтах сервера (якщо якийсь саме розсилає — зупиниться за хвилину-дві). Увімкнути — напиши «продовжити»."
    if cmd == "resume":
        for d in k.account_dirs():
            try:   # інший акаунт міг щойно зняти ту саму паузу
                os.remove(os.path.join(d, "paused"))
            except FileNotFoundError:
                pass
        return "▶️ Розсилка знову працює на всіх акаунтах.\n\n" + k.server_report(("schedule",))
    return k.server_report(cmd)


async def owner_commands(cl) -> int:
    """Непрочитані команди власника в особистих акаунту (COMMANDS). Повертає, скільки виконано."""
    done = 0
    # Без limit: акаунт у 81 групі, групи пишуть безперервно — чат власника за хвилини тоне нижче 40-го,
    # і з limit=40 команда лишалась без відповіді назавжди (під час вступу, поки груп 20, усе працювало).
    async for dl in cl.iter_dialogs():
        e = dl.entity
        if not isinstance(e, User) or e.id != k.OWNER:
            continue
        if not dl.unread_count:
            break
        # лише непрочитані: після команди акаунт міг сам написати власнику (🚀, тривога) — вони не мають її витіснити
        msgs = await cl.get_messages(e, limit=10, min_id=dl.dialog.read_inbox_max_id)
        for m in reversed(msgs):   # від старішого до новішого: «пауза», потім «аналіз» — звіт уже з паузою
            if m.out:
                continue
            if DRY:
                continue
            answer = reply_to(m.message or "")
            if answer is None:
                continue
            await cl.send_message(e, answer)
            done += 1
        if msgs and not DRY:
            # до id найновішого з ОБРОБЛЕНИХ: «прочитати все» з'їло б команду, що прийшла між читанням і позначкою
            await cl.send_read_acknowledge(e, max_id=msgs[0].id)
        break   # чат власника один
    return done


async def main():
    if k.broadcast_running():
        print("іде прогін розсилки — пропускаю цей раз")
        return
    try:
        seen = json.load(open(STATE))
    except Exception:
        seen = {}
    if not os.path.exists(STATE) and not SEED and not CMDS_ONLY:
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
        if CMDS_ONLY:
            return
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
