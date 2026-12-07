"""Вступ у групи зі списку TELEGRAM_TARGET_GROUPS партіями, з паузами 60–100 с.
Зупиняється при FloodWait / PeerFlood / ліміті груп — і пише про це власнику.
Прогрес у joined_done.txt: повторний запуск продовжує з того ж місця.
Запуск: venv/bin/python join_groups.py [скільки за раз, типово 20]"""
import os, sys, random, asyncio
from telethon import functions
from telethon.errors import (FloodWaitError, PeerFloodError, UserAlreadyParticipantError,
                             InviteRequestSentError, ChannelsTooMuchError, RPCError)
from telethon.errors.common import TypeNotFoundError
import common as k

LIMIT = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 20
TARGETS = [t.strip() for t in (k.CFG.get("TELEGRAM_TARGET_GROUPS") or "").split(",") if t.strip()]
DONE = os.path.join(k.BASE_DIR, "joined_done.txt")


async def main():
    global LIMIT
    if k.broadcast_started():
        # Групи, додані командою «додати», коли розсилка вже йде: розсилка і вступ ділять session.lock, тому вступаємо
        # лише стільки, щоб закінчити за 5 хв до наступного прогону (вступ — до 100 с на групу) і не зʼїсти його слот.
        m = k.minutes_to_post()
        if m is not None:
            LIMIT = min(LIMIT, max(0, (m - 5) * 60 // 100))
        if LIMIT == 0:
            print("до наступної розсилки замало часу — вступ у нові групи наступної години")
            return
    if k.broadcast_running():
        print("іде прогін розсилки — вступ у групи зараз не запускаємо, спробуй за годину")
        return
    done = set(open(DONE).read().split()) if os.path.exists(DONE) else set()
    todo = [t for t in TARGETS if t.lower() not in done]
    # Живий файл сесії: кеш груп лишається для розсилки. Викликати лише під session.lock (join_step.sh).
    cl, cp = k.client("join", live=os.environ.get("KIT_SESSION_LOCKED") == "1")
    await cl.connect()
    try:
        me = await cl.get_me()
        if me is None:   # Telegram завершив вхід: раніше тут був трейсбек щогодини і тиша (сирий/309 курсу)
            print("АКАУНТ ВИЛЕТІВ: Telegram завершив вхід на сервері")
            await k.alert_lost("вступ у групи")
            return
        who = getattr(me, "username", None) or me.first_name
        print(f"{who}: у списку {len(TARGETS)}, лишилось {len(todo)}, за цей раз до {LIMIT}")
        joined = already = req = fail = 0
        stop = None
        pause = 86400   # PeerFlood / ліміт груп — добу; FloodWait — скільки просить Telegram
        with open(DONE, "a") as log:
            for i, t in enumerate(todo[:LIMIT], 1):
                try:
                    await cl(functions.channels.JoinChannelRequest(t))
                    joined += 1; tag = "ВСТУПИВ"
                except UserAlreadyParticipantError:
                    already += 1; tag = "вже там"
                except InviteRequestSentError:
                    req += 1; tag = "заявка на модерацію"
                except FloodWaitError as e:
                    stop = f"FloodWait {e.seconds} с"; pause = e.seconds; break
                except PeerFloodError:
                    stop = "PeerFlood — Telegram вважає дії спамом"; break
                except ChannelsTooMuchError:
                    stop = "вичерпано ліміт груп на акаунті"; break
                except TypeNotFoundError:
                    tag = "вступ ок (відповідь не розпізнана)"  # вступ проходить, не падаємо
                except (ValueError, TypeError):
                    fail += 1; tag = "нема такої групи"
                except RPCError as e:
                    fail += 1; tag = type(e).__name__
                    if (getattr(e, "code", 0) or 0) >= 500:  # тимчасовий збій Telegram — повторимо наступною партією
                        tag += " (тимчасово, повторю пізніше)"
                print(f"  [{i}] {tag} -> {t}")
                if "тимчасово" not in tag:
                    log.write(t.lower() + "\n"); log.flush()
                if i < min(LIMIT, len(todo)):
                    await asyncio.sleep(random.randint(60, 100))
        done_now = set(open(DONE).read().split()) if os.path.exists(DONE) else set()
        left = len([t for t in TARGETS if t.lower() not in done_now])
        summary = f"вступив {joined} | вже був {already} | заявок {req} | помилок {fail} | лишилось {left}"
        print("\n" + summary)
        if stop:
            print("Вступ у групи зупинено:", stop)
            print(f"ПАУЗА {pause}")   # join_step.sh ставить join.stop саме на стільки
            if pause < 3600:   # коротка пауза — наступна година продовжить сама; без тривоги, щоб не злити щогодини
                return
            await k.alert(cl, f"⚠️ Вступ у групи зупинено: {who}\nПричина: {stop}\n{summary}\n"
                              f"Telegram просить паузу. Наступна спроба — автоматично, {k.wait_text(pause)}. "
                              "Якщо повторюється кілька днів — напиши Максу.")
        elif left == 0:
            print("СПИСОК ПРОЙДЕНО ПОВНІСТЮ")
        elif left < len(todo):   # партія щось пройшла (5xx Telegram не рахуються)
            # Учень бачить, що вступ іде, і скільки ще чекати (партія щогодини, join_step.sh).
            try:
                await k.alert(cl, f"⏳ {k.label()}: пройдено {len(TARGETS) - left} з {len(TARGETS)} груп. "
                                  f"Ще ~{-(-left // LIMIT)} год" + ("." if k.broadcast_started() else " — потім розсилка ввімкнеться сама."))
            except Exception as e:
                print("повідомлення про прогрес не надіслалось:", type(e).__name__)
    finally:
        await cl.disconnect()
        k.cleanup(cp)


if __name__ == "__main__":
    asyncio.run(main())
