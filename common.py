"""Спільне для допоміжних скриптів комплекту: конфіг з .env, перевірка «іде прогін»,
клієнт на копії сесії, тривога власнику. broadcast.py цього файла не використовує."""
import os
import re
import shutil
import subprocess
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

from dotenv import dotenv_values
from telethon import TelegramClient

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CFG = dotenv_values(os.path.join(BASE_DIR, ".env"))
SESSION = CFG.get("TELEGRAM_SESSION_NAME") or "sender"
OWNER = int(CFG["OWNER_ID"]) if (CFG.get("OWNER_ID") or "").strip().isdigit() else 0
BRAND = CFG.get("BRAND") or os.path.basename(BASE_DIR)
TOKEN = CFG.get("REPORT_BOT_TOKEN") or ""
CHAT = CFG.get("REPORT_CHAT_ID") or ""


def wait_text(seconds: float) -> str:
    """Через скільки join_step.sh (щогодини) знову спробує вступ після паузи від Telegram."""
    h = -(-max(int(seconds), 1) // 3600)
    if h >= 36:
        return f"приблизно через {-(-h // 24)} дн"
    return "приблизно через добу" if h >= 20 else f"приблизно через {h} год"


def next_post(cron: str | None = None, now: datetime | None = None) -> str:
    """Скільки до першого прогону розсилки цієї папки — за її рядком у crontab (install.sh --cron)."""
    try:
        if cron is None:
            cron = subprocess.run(["crontab", "-l"], capture_output=True, text=True, timeout=10).stdout
        line = next(l for l in cron.splitlines() if f"{BASE_DIR}/" in l and "broadcast.py" in l)
        minute, hour = line.split()[:2]
        even = int(hour.split("-")[0]) % 2 if hour[0].isdigit() else 0   # «0 */2» або «40 1-23/2»
        now = (now or datetime.now()).replace(second=0, microsecond=0)
        for add in range(3, 125):   # слот за 1–2 хв може зайняти сам join_step (session.lock) — не обіцяємо його
            t = now + timedelta(minutes=add)
            if t.minute == int(minute) and t.hour % 2 == even:
                h, m = divmod(add, 60)
                return f"приблизно через {h} год {m} хв" if h else f"приблизно через {m} хв"
    except Exception:
        pass
    return "протягом 2 годин"


# @SpamBot відповідає мовою акаунта — маркери «все чисто» для всіх мов, що бачили.
SPAM_OK = ("no limits are currently applied", "free as a bird",
           "свободен от каких-либо ограничений", "вільний від будь-яких обмежень")


async def spam_reply(cl) -> str:
    """Відповідь @SpamBot саме на наш /start («» — не відповів)."""
    import asyncio
    sent = await cl.send_message("SpamBot", "/start")
    for _ in range(6):
        await asyncio.sleep(5)
        msgs = await cl.get_messages("SpamBot", limit=3, min_id=sent.id)
        reply = next((m.message for m in msgs if m.message and not m.out), "").strip()
        if reply:
            return reply
    return ""


def spam_clean(reply: str) -> bool:
    return any(m in reply.lower() for m in SPAM_OK)


PAUSE = os.path.join(BASE_DIR, "paused")   # є файл — broadcast.py пропускає прогін (команда власника «пауза»)


def status_text() -> str:
    """Відповідь власнику на «статус»: групи, остання і наступна розсилка, пауза."""
    groups = [t for t in (CFG.get("TELEGRAM_TARGET_GROUPS") or "").split(",") if t.strip()]
    try:
        done = len(set(open(os.path.join(BASE_DIR, "joined_done.txt")).read().split()))
    except OSError:
        done = 0
    lines = [f"📊 {label()}",
             f"Групи: пройдено {min(done, len(groups))} з {len(groups)}"]
    last = None
    try:
        with open(os.path.join(BASE_DIR, "cron.log"), "rb") as f:
            f.seek(max(0, os.path.getsize(f.name) - 300_000))
            tail = f.read().decode("utf-8", "replace")
        last = re.findall(r"^(\d{4}-\d\d-\d\d \d\d:\d\d).*ФІНІШ \| варіант: \S+ \| надіслано: (\d+) .*усього: (\d+)", tail, re.M)
    except OSError:
        pass
    if os.path.exists(PAUSE):
        lines.append("Розсилка: ⏸ на паузі. Увімкнути — напиши «продовжити».")
    else:
        lines.append(f"Розсилка: працює, наступна — {next_post()}.")
    if last:
        t, sent, total = last[-1]
        lines.append(f"Остання: {t[8:10]}.{t[5:7]} {t[11:]} — пост у {sent} з {total} груп.")
    else:
        lines.append("Остання: ще не було.")
    lines.append("Команди: статус · пауза · продовжити")
    return "\n".join(lines)


def label() -> str:
    """«Акаунт 2 (name)» для повідомлень учню: номер — з назви папки (broadcast-2), як у розкладі install.sh."""
    m = re.fullmatch(r"broadcast-(\d+)", os.path.basename(BASE_DIR))
    return f"Акаунт {int(m.group(1)) if m else 1} ({BRAND})"


def broadcast_running() -> bool:
    """Поки іде прогін, сесію не чіпає більше ніхто: дві сесії на одному auth key —
    Telegram рве з'єднання розсилки («account is likely misusing the session»)."""
    # Саме процес розсилки (а не редактор чи tail, у яких у рядку теж є «broadcast.py»)
    # і саме ЦІЄЇ папки: інші акаунти на сервері (/root/broadcast-2, ...) нам не заважають.
    out = subprocess.run(["pgrep", "-f", r"venv/bin/python broadcast\.py"], capture_output=True, text=True).stdout
    here = os.path.realpath(BASE_DIR)
    for pid in out.split():
        try:
            if os.path.realpath(f"/proc/{pid}/cwd") == here:
                return True
        except OSError:
            pass
    return False


def require_api():
    """Перевірити ключі ДО копії файла сесії, щоб порожній api_id не лишав трейсбек."""
    api_id = (CFG.get("TELEGRAM_API_ID") or "").strip()
    api_hash = (CFG.get("TELEGRAM_API_HASH") or "").strip()
    if not api_id.isascii() or not api_id.isdigit() or int(api_id) <= 0:
        raise SystemExit("Invalid TELEGRAM_API_ID")
    if not re.fullmatch(r"[a-fA-F0-9]{32}", api_hash):
        raise SystemExit("Invalid TELEGRAM_API_HASH")
    return int(api_id), api_hash


def client(tag: str, live: bool = False):
    """Клієнт на КОПІЇ файла сесії -> (client, копія). live=True — на самому файлі сесії
    (лише під session.lock, коли розсилка точно не йде: так Telegram-кеш груп лишається
    в сесії і перший прогін не резолвить 81 юзернейм заново)."""
    api_id, api_hash = require_api()  # до копії: щоб не лишати її при поганому .env
    if live:
        return TelegramClient(os.path.join(BASE_DIR, SESSION), api_id, api_hash, receive_updates=False), None
    cp = os.path.join(BASE_DIR, f".{tag}_{SESSION}")
    shutil.copy(os.path.join(BASE_DIR, SESSION + ".session"), cp + ".session")
    return TelegramClient(cp, api_id, api_hash, receive_updates=False), cp


def save_json(path: str, data) -> None:
    """Атомарний запис: обрив чи перезавантаження посеред запису не лишить порожній файл."""
    import json
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def cleanup(cp) -> None:
    if not cp:
        return
    for suffix in (".session", ".session-journal"):
        try:
            os.remove(cp + suffix)
        except OSError:
            pass


async def send_owner(cl, text: str) -> None:
    """ЛС власнику. Числовий id Telethon знає лише після того, як бачив цього користувача:
    тому власник має один раз написати акаунту розсилки, а ми при промаху кешу читаємо
    список діалогів і пробуємо ще раз."""
    me = await cl.get_me()
    if me.id == OWNER:
        raise RuntimeError("OWNER_ID = id цього акаунта: повідомлення впало б у «Збережені» "
                           "і пішло б у групи як оголошення. Вкажи id ОСОБИСТОГО акаунта.")
    try:
        await cl.send_message(OWNER, text)
    except ValueError:
        await cl.get_dialogs()
        await cl.send_message(OWNER, text)


async def alert(cl, text: str) -> None:
    """Через бота, якщо він є; інакше в ЛС власнику з цього акаунта; інакше лише друк."""
    if TOKEN and CHAT:
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{TOKEN}/sendMessage",
            data=urllib.parse.urlencode({"chat_id": CHAT, "text": text}).encode())
        urllib.request.urlopen(req, timeout=30).read()
    elif OWNER:
        await send_owner(cl, text)
    else:
        print("ТРИВОГА не надіслана (OWNER_ID порожній):", text)
        return
    print("тривогу надіслано власнику")
