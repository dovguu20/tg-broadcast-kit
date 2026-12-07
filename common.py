"""Спільне для допоміжних скриптів комплекту: конфіг з .env, перевірка «іде прогін»,
клієнт на копії сесії, тривога власнику. broadcast.py цього файла не використовує."""
import fcntl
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


def minutes_to_post(cron: str | None = None, now: datetime | None = None, base: str | None = None, start: int = 0):
    """Хвилин до наступного прогону розсилки цієї папки — за її рядком у crontab (install.sh --cron); None — рядка нема."""
    try:
        if cron is None:
            cron = subprocess.run(["crontab", "-l"], capture_output=True, text=True, timeout=10).stdout
        line = next(l for l in cron.splitlines() if f"{base or BASE_DIR}/" in l and "broadcast.py" in l)
        minute, hour = line.split()[:2]
        even = int(hour.split("-")[0]) % 2 if hour[0].isdigit() else 0   # «0 */2» або «40 1-23/2»
        now = (now or datetime.now()).replace(second=0, microsecond=0)
        for add in range(start, 125):
            t = now + timedelta(minutes=add)
            if t.minute == int(minute) and t.hour % 2 == even:
                return add
    except Exception:
        pass
    return None


def next_post(cron: str | None = None, now: datetime | None = None, base: str | None = None) -> str:
    """Скільки до першого прогону розсилки цієї папки — текстом для учня."""
    add = minutes_to_post(cron, now, base, start=3)   # слот за 1–2 хв може зайняти сам join_step (session.lock) — не обіцяємо його
    if add is None:
        return "протягом 2 годин"
    h, m = divmod(add, 60)
    return f"приблизно через {h} год {m} хв" if h else f"приблизно через {m} хв"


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


def account_dirs() -> list:
    """Усі акаунти розсилки на сервері: папки-сусіди broadcast, broadcast-2, ... з .env (як у setup.sh)."""
    root, found = os.path.dirname(BASE_DIR), []
    for name in os.listdir(root):
        m = re.fullmatch(r"broadcast(?:-(\d+))?", name)
        if m and os.path.isfile(os.path.join(root, name, ".env")):
            found.append((int(m.group(1) or 1), os.path.join(root, name)))
    dirs = [d for _, d in sorted(found)]
    return dirs if BASE_DIR in dirs else [BASE_DIR]


def label(base: str | None = None) -> str:
    """«Акаунт 2 (name)» для повідомлень учню: номер — з назви папки (broadcast-2), як у розкладі install.sh."""
    base = base or BASE_DIR
    m = re.fullmatch(r"broadcast-(\d+)", os.path.basename(base))
    brand = BRAND if base == BASE_DIR else (dotenv_values(os.path.join(base, ".env")).get("BRAND") or os.path.basename(base))
    return f"Акаунт {int(m.group(1)) if m else 1} ({brand})"


def _read(path: str, tail: int = 300_000) -> str:
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - tail))
            return f.read().decode("utf-8", "replace")
    except OSError:
        return ""


PARTS = ("groups", "broadcast", "schedule", "spam")


def account_report(d: str, cron: str, parts=PARTS, now: datetime | None = None) -> list:
    """Рядки звіту про один акаунт (папку d) для команд власника: групи, розсилка, розклад, @SpamBot."""
    now = now or datetime.now()
    cfg = dotenv_values(os.path.join(d, ".env"))
    groups = [t for t in (cfg.get("TELEGRAM_TARGET_GROUPS") or "").split(",") if t.strip()]
    joining = f"{d}/join_step.sh # tg-join-temp" in cron
    line = next((l for l in cron.splitlines() if f"{d}/" in l and "broadcast.py" in l), "")
    paused = os.path.exists(os.path.join(d, "paused"))
    out = [label(d)]
    if "groups" in parts:
        done = min(len(set(_read(os.path.join(d, "joined_done.txt")).split())), len(groups))
        log = _read(os.path.join(d, "join.log"))
        s = f"Групи: пройдено {done} з {len(groups)}"
        if log:
            s += (f" (вступив {log.count('] ВСТУПИВ ->')}, заявки на модерацію {log.count('] заявка на модерацію ->')}, "
                  f"нема групи {log.count('] нема такої групи ->')})")
        if joining:
            stop = os.path.join(d, "join.stop")
            wait = os.path.getmtime(stop) - now.timestamp() if os.path.exists(stop) else 0
            s += (f". ⏸ Telegram попросив паузу у вступі — продовжить сам, {wait_text(wait)}" if wait > 0
                  else f". Вступає далі, ще ~{max(1, -(-(len(groups) - done) // 20))} год")
        out.append(s)
    if not line:
        if "broadcast" in parts or "schedule" in parts:
            out.append("Розсилка: увімкнеться сама, коли акаунт вступить у групи." if joining
                       else "Розсилка: не налаштована до кінця — запусти майстер ще раз.")
        return out
    if "broadcast" in parts:
        runs = re.findall(r"^(\d{4}-\d\d-\d\d \d\d:\d\d).*ФІНІШ \| варіант: \S+ \| надіслано: (\d+) .*усього: (\d+)",
                          _read(os.path.join(d, "cron.log")), re.M)
        today = [r for r in runs if r[0][:10] == now.strftime("%Y-%m-%d")]
        out.append("Розсилка: ⏸ на паузі (увімкнути — «продовжити»)" if paused else "Розсилка: працює ✅")
        if runs:
            t, sent, total = runs[-1]
            out.append(f"Остання: {t[8:10]}.{t[5:7]} {t[11:]} — пост у {sent} з {total} груп. "
                       f"Сьогодні розсилок: {len(today)}, постів: {sum(int(r[1]) for r in today)}")
        else:
            out.append("Остання: ще не було")
    if "schedule" in parts:
        minute, hour = line.split()[:2]
        odd = hour[0].isdigit() and int(hour.split("-")[0]) % 2
        s = f"Розклад: кожні 2 год о :{int(minute):02d} ({'непарні' if odd else 'парні'} години)"
        out.append(s + (", зараз на паузі" if paused else f", наступна — {next_post(cron, now, d)}"))
    if "spam" in parts:
        res = re.findall(r"^(?:(\d\d\.\d\d) )?\S+: (чисто|ОБМЕЖЕННЯ) \|", _read(os.path.join(d, "spamcheck.log"), 20_000), re.M)
        if res:
            when, state = res[-1]
            out.append(f"@SpamBot: {'чисто' if state == 'чисто' else '⚠️ є обмеження'}" + (f" (перевірка {when})" if when else ""))
    return out


HELP = ("Команди (пиши будь-якому акаунту розсилки зі свого особистого):\n"
        "аналіз — усе про всі акаунти\n"
        "групи — як іде вступ у групи\n"
        "розсилка — чи йде і скільки груп отримують пост\n"
        "розклад — коли наступні розсилки\n"
        "пауза / продовжити — зупинити / увімкнути всі акаунти\n"
        "додати — додати свої групи на всі акаунти\n"
        "команди — цей список")


# ponytail: стеля — прогін іде по групах з паузою до 40 с, 150 груп ≈ 100 хв < timeout 7000 с у crontab.example
# і < 2 год між прогонами. Більше груп — ділити список на кілька прогонів.
MAX_GROUPS = 150
CRON_LOCK = "/tmp/.tg-broadcast-cron.lock"   # той самий замок, що в setup.sh / install.sh / join_step.sh


def parse_tags(text: str) -> tuple:
    """Теги груп з повідомлення власника: @name або посилання t.me/name — через пробіл, кому, у стовпчик.
    Голе слово без @ — не тег: інакше «ок», «thanks» у відповідь стали б групами на всіх акаунтах.
    -> (["@name", ...] без повторів, [що схоже на тег, але не підійшло])"""
    tags, bad, seen = [], [], set()
    for tok in re.split(r"[\s,;]+", text):
        tok = tok.strip().rstrip(".")
        m = re.fullmatch(r"(?:https?://)?(?:www\.)?(?:t|telegram)\.me/([^/?#]+)(?:/\d+)?/?(?:\?.*)?", tok, re.I)
        if not m and not tok.startswith("@"):
            continue
        name = m.group(1) if m else tok[1:]
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,31}", name):   # приватні t.me/+… і joinchat сюди не проходять
            bad.append(tok)
        elif name.lower() not in seen:
            seen.add(name.lower())
            tags.append("@" + name)
    return tags, bad


def _crontab() -> str:
    got = subprocess.run(["crontab", "-l"], capture_output=True, text=True, timeout=10)
    if got.returncode != 0:   # не прочитали розклад — нічого не пишемо, інакше стерли б його
        raise RuntimeError("не вдалось прочитати crontab: " + got.stderr.strip())
    return got.stdout


def _targets(d: str) -> list:
    return [t.strip() for t in (dotenv_values(os.path.join(d, ".env")).get("TELEGRAM_TARGET_GROUPS") or "").split(",") if t.strip()]


def _schedule_join(dirs: list, cron: str) -> None:
    """Вступ — той самий join_step.sh щогодини, що й при установці (setup.sh, крок 6/6), для кожної папки,
    де в списку є групи, яких нема в joined_done.txt. За станом, а не за «що щойно додали»: якщо минулого разу
    crontab не записався, наступне «додати» поставить вступ і для вже доданих груп. Викликати під CRON_LOCK."""
    add = []
    for d in dirs:
        done = set(_read(os.path.join(d, "joined_done.txt")).split())
        if f"{d}/join_step.sh # tg-join-temp" in cron or all(t.lower() in done for t in _targets(d)):
            continue
        m = re.fullmatch(r"broadcast-(\d+)", os.path.basename(d))
        n = int(m.group(1)) if m else 1
        add.append(f"{(7 + (n - 1) * 20) % 60} * * * * bash {d}/join_step.sh # tg-join-temp")
    if add:
        subprocess.run(["crontab", "-"], input=cron.rstrip("\n") + "\n" + "\n".join(add) + "\n",
                       text=True, check=True, timeout=10)


def add_groups(tags: list) -> str:
    """Дописати групи в TELEGRAM_TARGET_GROUPS усіх ГОТОВИХ акаунтів сервера (є в crontab) і поставити вступ у них.
    Недоведений майстром акаунт не чіпаємо: рядок вступу в кроні майстер прийняв би за «акаунт готовий». -> відповідь власнику."""
    import fcntl
    import tempfile
    with open(CRON_LOCK, "a") as lock:   # і .env, і crontab: два акаунти одночасно «додати» не перетруть одне одного
        fcntl.flock(lock, fcntl.LOCK_EX)
        cron = _crontab()
        dirs = [d for d in account_dirs() if f"{d}/" in cron]
        added, had, full, changed = [], [], [], []
        for d in dirs:
            path = os.path.join(d, ".env")
            cur = _targets(d)
            have = {t.lower().removeprefix("@") for t in cur}
            fresh = [t for t in tags if t.lower().removeprefix("@") not in have]
            room = max(0, MAX_GROUPS - len(cur))
            had += [t for t in tags if t not in fresh and t not in had]
            if len(fresh) > room:
                full.append(f"{label(d)}: не влізло {len(fresh) - room}")
                fresh = fresh[:room]
            if not fresh:
                continue
            lines = open(path, encoding="utf-8").read().splitlines()
            line = "TELEGRAM_TARGET_GROUPS=" + ",".join(cur + fresh)
            i = next((i for i, l in enumerate(lines) if l.startswith("TELEGRAM_TARGET_GROUPS=")), None)
            if i is None:
                lines.append(line)
            else:
                lines[i] = line
            fd, tmp = tempfile.mkstemp(dir=d, prefix=".env.")   # 0600 одразу
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
            changed.append(d)
            added += [t for t in fresh if t not in added]
        _schedule_join(dirs, cron)
    out = []
    if added:
        out.append(f"✅ Додано {len(added)} груп на акаунти ({len(changed)} з {len(dirs)}): " + ", ".join(added))
        out.append("Акаунти самі вступлять у нові групи — між розсилками, до 20 на годину. "
                   "Після вступу пост піде і туди. Як іде — напиши «групи».")
    elif not dirs:
        out.append("Нема жодного акаунта, доведеного майстром до кінця, — групи нікуди додати.")
    else:
        out.append("Нових груп не додано.")
    if had:
        out.append("Вже були в списку: " + ", ".join(had))
    if full:
        out.append(f"Ліміт — {MAX_GROUPS} груп на акаунт. " + "; ".join(full))
    return "\n".join(out)


def broadcast_started(base: str | None = None) -> bool:
    """Розсилка цієї папки вже ходила (є прогін у cron.log) — тобто вступ іде в ДОДАНІ групи, а не при установці."""
    return "ФІНІШ |" in _read(os.path.join(base or BASE_DIR, "cron.log"))


def server_report(parts=PARTS, cron: str | None = None, now: datetime | None = None) -> str:
    """Відповідь на «аналіз» (і «групи», «розсилка», «розклад» — його частини) по ВСІХ акаунтах сервера."""
    now = now or datetime.now()
    if cron is None:
        try:
            cron = subprocess.run(["crontab", "-l"], capture_output=True, text=True, timeout=10).stdout
        except Exception:
            cron = ""
    dirs = account_dirs()
    blocks = ["\n".join(account_report(d, cron, parts, now)) for d in dirs]
    return f"📊 Сервер: акаунтів {len(dirs)} · {now:%d.%m %H:%M}\n\n" + "\n\n".join(blocks) + "\n\n" + HELP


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


def lost_text(what: str) -> str:
    """Учню: акаунт вилетів (Telegram завершив вхід) і як повернути. Номер — як у меню майстра (setup.sh pick_menu)."""
    dirs = account_dirs()
    n = dirs.index(BASE_DIR) + 1 if BASE_DIR in dirs else 1
    return (f"⛔️ {label()} вилетів: Telegram завершив його вхід на сервері, тому {what} стоїть.\n"
            "1) Відкрий цей акаунт на телефоні: чи він працює, чи нема повідомлення від Telegram "
            "про блокування чи заморозку (Frozen).\n"
            f"2) Якщо працює — зайди на сервер, встав команду установки, напиши «перевірити», потім номер {n} і увійди заново "
            "(QR-код). Пройдене не загубиться.\nНе виходить — напиши Максу.")


async def _via_neighbor(text: str) -> bool:
    """З мертвого входу не написати — пишемо власнику з іншого акаунта цього сервера.
    Лише коли його session.lock вільний: друга сесія на тому ж ключі порвала б його розсилку."""
    for d in account_dirs():
        if d == BASE_DIR:
            continue
        cfg = dotenv_values(os.path.join(d, ".env"))
        api_id = (cfg.get("TELEGRAM_API_ID") or "").strip()
        api_hash = (cfg.get("TELEGRAM_API_HASH") or "").strip()
        session = os.path.join(d, (cfg.get("TELEGRAM_SESSION_NAME") or "sender").strip())
        if not (api_id.isdigit() and re.fullmatch(r"[a-fA-F0-9]{32}", api_hash) and os.path.exists(session + ".session")):
            continue
        with open(os.path.join(d, "session.lock"), "a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                print("через", label(d), "зараз не можна: він розсилає чи вступає")
                continue
            cl = None
            try:
                cl = TelegramClient(session, int(api_id), api_hash, receive_updates=False)   # битий .session — до наступного
                await cl.connect()
                if await cl.get_me() is None:   # сусід теж вилетів
                    continue
                await send_owner(cl, text)
                print("тривогу надіслано власнику через", label(d))
                return True
            except Exception as e:
                print("через", label(d), "не вдалось:", type(e).__name__)
            finally:
                if cl:
                    await cl.disconnect()
    return False


async def alert_lost(what: str) -> bool:
    """Вхід цього акаунта мертвий (get_me() = None): з нього самого учню не написати, і вступ чи розсилка
    мовчки падали щогодини (сирий/309 курсу). Пишемо ботом або з сусіднього акаунта, раз на добу.
    False — не вдалось, наступний запуск спробує знову."""
    state = os.path.join(BASE_DIR, "lost_state.txt")
    day = datetime.now().strftime("%Y-%m-%d")
    if _read(state).strip() == day:
        print("про вихід акаунта сьогодні вже повідомлено")
        return True
    text = lost_text(what)
    sent = False
    if TOKEN and CHAT:
        try:
            await alert(None, text)
            sent = True
        except Exception as e:   # битий токен чи мережа — не трейсбек щогодини, а спроба через сусіда
            print("бот не надіслав:", type(e).__name__)
    if not sent:
        sent = bool(OWNER) and await _via_neighbor(text)
    if sent:
        with open(state, "w") as f:   # лише після успішної відправки
            f.write(day)
    else:
        print("ТРИВОГА про вихід акаунта не надіслана (нема живого сусіда чи бота):", text)
    return sent


if __name__ == "__main__":
    # Те саме, що «додати» в Telegram, — для Термінала чи помічника на сервері:
    #   cd /root/broadcast && venv/bin/python common.py @група1 @група2 ...
    import sys
    found, wrong = parse_tags(" ".join(sys.argv[1:]))
    if wrong:
        print("Не схоже на тег групи (потрібен публічний @тег, не приватне посилання):", ", ".join(wrong))
    print(add_groups(found) if found else "Напиши теги груп після команди: venv/bin/python common.py @група1 @група2")
