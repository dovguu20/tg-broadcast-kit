"""Перевірки для майстра setup.sh. Режими: saved | owner | find_owner | spam | joining | running | done.
find_owner: 0 і «id\tім'я» — хто щойно написав «старт», 1 — ще ніхто. spam: 0 чисто, 1 обмеження, 4 не відповів.
owner: 0 = власник уже писав акаунту, 1 = ще ні, 2 = OWNER_ID це сам акаунт розсилки.
Будь-який режим: 5 — Telegram завершив вхід на сервері (акаунт «вилетів»), 3 — інша помилка (мережа тощо).
joining / running / done — повідомлення учню в особисті (заодно перевірка, що сповіщення доходять)."""
import os
import sys
import time
import asyncio
from telethon.errors import AuthKeyDuplicatedError, UnauthorizedError
from telethon.tl.types import User
import common as k


# Вступ: 81 група партіями по 20 щогодини (join_step.sh), між вступами 60–100 с —
# список проходить за 3,5–4 години. Розсилка вмикається лише після нього.
START_WORDS = ("старт", "start", "cnfhn")   # cnfhn — «старт» в англійській розкладці


def joining() -> str:
    """Повторний запуск майстра бачить і паузу від Telegram, і вже пройдений список (join_step.sh)."""
    head = f"🟢 {k.label()} підключено, сповіщення доходять. "
    stop = os.path.join(k.BASE_DIR, "join.stop")
    left = os.path.getmtime(stop) - time.time() if os.path.exists(stop) else 0
    if left > 0:
        return head + f"Telegram попросив паузу у вступі в групи — наступна спроба автоматично, {k.wait_text(left)}. " \
                      "Коли закінчить, прийде «✅ … вступив у групи»."
    try:
        passed = "СПИСОК ПРОЙДЕНО ПОВНІСТЮ" in open(os.path.join(k.BASE_DIR, "join.log"), encoding="utf-8", errors="replace").read()
    except OSError:
        passed = False
    if passed:
        return head + "Вступ у групи пройдено, вмикаю розсилку — протягом години прийде «✅ … вступив у групи»."
    return head + "Зараз він вступає в групи — близько 4 годин. " \
                  "Коли закінчить, прийде «✅ … вступив у групи», і розсилка ввімкнеться сама. " \
                  "Як іде — напиши мені «аналіз»."


MESSAGES = {
    "joining": joining,
    "running": lambda: f"✅ Перевірка пройдена: {k.label()} підключено, " + (
        "розсилка на паузі ⏸ — увімкнути: напиши акаунту «продовжити»." if os.path.exists(k.PAUSE)
        else "розсилка працює за розкладом, кожні 2 години."),
    "done": lambda: f"✅ {k.label()} вступив у нові групи — пост піде і туди " + ("після «продовжити» (зараз пауза ⏸)." if os.path.exists(k.PAUSE) else "з наступної розсилки.") if k.broadcast_started() else f"✅ {k.label()} вступив у групи, " + (
        "але розсилка на паузі ⏸ — увімкнути: напиши акаунту «продовжити»." if os.path.exists(k.PAUSE)
        else f"розсилка увімкнена. Перша розсилка — {k.next_post()}, далі кожні 2 години."),
}


async def main(mode: str) -> int:
    cl, cp = k.client("wiz")
    await cl.connect()
    try:
        if await cl.get_me() is None:   # лише вихід (401); флуд чи заморозка — не «вилетів»
            print("  (Telegram завершив вхід на сервері)")
            return 5
        if mode == "saved":
            msgs = await cl.get_messages("me", limit=2)
            for label, m in zip("AB", msgs):
                print(f"  {label}: «{(m.message or '[медіа без тексту]').replace(chr(10), ' ')[:70]}»")
            if len(msgs) < 2:
                print("  (у «Збережених» менше двох повідомлень)")
            return 0 if len(msgs) == 2 else 1
        if mode == "owner":
            me = await cl.get_me()
            if me.id == k.OWNER:
                return 2
            await cl.get_dialogs()
            try:
                await cl.get_input_entity(k.OWNER)
                return 0
            except ValueError:
                return 1
        if mode == "find_owner":
            # Хто щойно написав акаунту «старт» — це і є власник (замість @userinfobot).
            me = await cl.get_me()
            since = time.time() - 3 * 3600
            async for d in cl.iter_dialogs(limit=40):
                e, m = d.entity, d.message
                if not isinstance(e, User) or e.bot or e.is_self or e.id == me.id or not m or m.out:
                    continue
                if m.date.timestamp() < since:
                    continue
                if "".join(ch for ch in (m.message or "").lower() if ch.isalpha()) in START_WORDS:
                    name = " ".join(x for x in (e.first_name, e.last_name) if x) or "без імені"
                    print(f"{e.id}\t{name}" + (f" (@{e.username})" if e.username else ""))
                    return 0
            return 1
        if mode == "spam":
            reply = await k.spam_reply(cl)
            print(reply[:400])
            return 4 if not reply else 0 if k.spam_clean(reply) else 1
        if mode in MESSAGES:
            await k.alert(cl, MESSAGES[mode]())
            return 0
        raise SystemExit(f"невідомий режим {mode}")
    except (UnauthorizedError, AuthKeyDuplicatedError) as err:  # вхід скасовано: «нема зв'язку» тут неправда
        print(f"  (Telegram завершив вхід на сервері: {type(err).__name__})")
        return 5
    finally:
        await cl.disconnect()
        k.cleanup(cp)


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main(sys.argv[1])))
    except SystemExit:
        raise
    except Exception as err:  # мережа — це не «ти ще не написав»
        print(f"  (перевірка не вдалась: {type(err).__name__})")
        sys.exit(3)
