"""Щоденна перевірка @SpamBot. Пише власнику ТІЛЬКИ коли є обмеження або перевірка не вдалась.
Чекає до години, поки закінчиться прогін розсилки (дві сесії одночасно — обрив розсилки)."""
import os, time, asyncio
import common as k

STATE = os.path.join(k.BASE_DIR, "spamcheck_state.txt")


async def main():
    for _ in range(60):
        if not k.broadcast_running():
            break
        await asyncio.sleep(60)
    else:
        print("розсилка не закінчилась за годину, перевірку пропускаю")
        return
    cl, cp = k.client("spam")
    await cl.connect()
    try:
        me = await cl.get_me()
        who = getattr(me, "username", None) or me.first_name
        reply = await k.spam_reply(cl)   # чекаємо відповідь саме на цей /start, а не стару
        if not reply:
            print(f"{who}: @SpamBot не відповів — перевірку пропускаю (це не обмеження)")
            return
        clean = k.spam_clean(reply)
        print(f"{time.strftime('%d.%m')} {who}: {'чисто' if clean else 'ОБМЕЖЕННЯ'} | {reply[:120]}")   # дата — для «аналіз»
        if clean:
            return
        sig = time.strftime("%Y-%m-%d")  # та сама проблема — не частіше разу на добу
        try:
            if open(STATE).read().strip() == sig:
                print("вже повідомлено сьогодні")
                return
        except Exception:
            pass
        await k.alert(cl, f"⚠️ @SpamBot: обмеження на акаунті {who}\n\n{reply[:600]}\n\n"
                          "Обмеження зазвичай знімається саме за кілька днів. Напиши @SpamBot з акаунта "
                          "розсилки, що це помилка. Розсилка тим часом працює далі, просто частина постів не пройде.")
        open(STATE, "w").write(sig)  # лише після успішної відправки
    finally:
        await cl.disconnect()
        k.cleanup(cp)


if __name__ == "__main__":
    asyncio.run(main())
