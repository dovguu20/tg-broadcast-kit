#!/usr/bin/env python3
"""Офлайн-перевірки неінтерактивного встановлення. До Telegram не підключається.

Запуск (з бібліотеками комплекту): venv/bin/python tests/test_noninteractive.py
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import login_phone  # noqa: E402
from telethon.errors import SessionPasswordNeededError  # noqa: E402

HASH = "a" * 32
API_ID = "424242"
OWNER = "123456789"
PHONE_BAD = "NOTAPHONE-ZXQ-SECRET"
CODE_SECRET = "CODE-ZXQ-918273"
PASSWORD_SECRET = "CLOUD-ZXQ-secret"


def check(name: str, cond: bool, detail: object = "") -> None:
    if not cond:
        raise SystemExit(f"FAIL {name}\n{detail}")
    print("ok  ", name)


def write_env(directory: Path, **overrides: str) -> None:
    values = {
        "TELEGRAM_API_ID": API_ID,
        "TELEGRAM_API_HASH": HASH,
        "OWNER_ID": OWNER,
        "TELEGRAM_SESSION_NAME": "sender",
        "BRAND": "",
    }
    values.update(overrides)
    lines = [f"{key}={value}" for key, value in values.items()]
    (directory / ".env").write_text("\n".join(lines) + "\n", encoding="utf-8")


def clean_env(**extra: str) -> dict:
    env = {"PATH": os.environ.get("PATH", ""), "HOME": os.environ.get("HOME", ""), "LANG": "C.UTF-8"}
    env.update(extra)
    return env


class BoomClient:
    def __init__(self, *args, **kwargs):
        raise AssertionError("TelegramClient не можна створювати на цьому шляху")


def without_client(fn):
    real = login_phone.TelegramClient
    login_phone.TelegramClient = BoomClient
    try:
        return fn()
    finally:
        login_phone.TelegramClient = real


def capture_run(mode: str, base: Path, env_updates: dict, resend: bool = False):
    saved = {key: os.environ.get(key) for key in login_phone.SECRET_KEYS}
    for key in login_phone.SECRET_KEYS:
        os.environ.pop(key, None)
    os.environ.update(env_updates)
    buf_out = []

    class Stream:
        def write(self, text):
            buf_out.append(text)
            return len(text)

        def flush(self):
            pass

    real_stdout = sys.stdout
    sys.stdout = Stream()
    try:
        code = without_client(lambda: asyncio.run(login_phone.run(mode=mode, resend=resend, base=base)))
    finally:
        sys.stdout = real_stdout
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    return code, "".join(buf_out)


def test_decisions() -> None:
    pending_code = {"stage": "code", "phone": "+100000000", "phone_code_hash": "h"}
    pending_pw = {"stage": "password", "phone": "+100000000", "phone_code_hash": "h"}
    check("send: вже авторизований", login_phone.send_code_decision(True, True, pending_code, False) == "already_authorized")
    check("send: код уже висить", login_phone.send_code_decision(False, True, pending_code, False) == "code_already_pending")
    check("send: чекаємо пароль", login_phone.send_code_decision(False, True, pending_pw, False) == "password_needed")
    check("send: --resend все одно шле", login_phone.send_code_decision(False, True, pending_code, True) == "send")
    check("send: без файла сесії старий хеш непридатний", login_phone.send_code_decision(False, False, pending_code, False) == "send")
    check("send: нема очікування", login_phone.send_code_decision(False, True, None, False) == "send")
    check("send: номер виправили — шлемо новий код", login_phone.send_code_decision(False, True, pending_code, False, "+380999999999") == "send")
    check("send: той самий номер — код уже висить", login_phone.send_code_decision(False, True, pending_code, False, pending_code["phone"]) == "code_already_pending")
    check("precheck: нема сесії", login_phone.sign_in_precheck(False, pending_code, "12345", "") == "session_missing")
    check("precheck: пароль ще не дали", login_phone.sign_in_precheck(True, pending_pw, "", "") == "password_needed")
    check("precheck: пароль є — треба підключатись", login_phone.sign_in_precheck(True, pending_pw, "", "secret") is None)
    check("precheck: код є — треба підключатись", login_phone.sign_in_precheck(True, pending_code, "12345", "") is None)
    check("precheck: сесія є, коду нема — перевірити, чи вже увійшли", login_phone.sign_in_precheck(True, None, "", "") is None)


def test_phone_and_pending(tmp: Path) -> None:
    try:
        login_phone.normalize_phone("  ")
        check("порожній номер", False)
    except ValueError as exc:
        check("порожній номер", str(exc) == "phone_missing")
    try:
        login_phone.normalize_phone(PHONE_BAD)
        check("битий номер", False)
    except ValueError as exc:
        check("битий номер", str(exc) == "invalid_phone_format" and PHONE_BAD not in str(exc))
    check("номер з пробілами і дужками", login_phone.normalize_phone("+380 (67) 000-00-00") == "+380670000000")

    path = tmp / "sender.login-pending.json"
    login_phone.save_pending(path, {
        "stage": "code", "phone": "+10000000000", "phone_code_hash": "hash",
        "code": CODE_SECRET, "password": PASSWORD_SECRET, "delivery": "SentCodeTypeApp", "timeout": 60,
    })
    text = path.read_text(encoding="utf-8")
    check("pending без коду і пароля", CODE_SECRET not in text and PASSWORD_SECRET not in text and "hash" in text)
    check("pending права 600", stat.S_IMODE(path.stat().st_mode) == 0o600)


class FakeClient:
    def __init__(self, need_password=False, authorized=False, bad_password=False):
        self.need_password = need_password
        self.authorized = authorized
        self.bad_password = bad_password
        self.calls = []

    async def is_user_authorized(self):
        return self.authorized

    async def sign_in(self, **kwargs):
        self.calls.append(kwargs)
        if "code" in kwargs and self.need_password:
            raise SessionPasswordNeededError(request=None)
        if "password" in kwargs and "code" not in kwargs:
            if self.bad_password:
                raise RuntimeError("bad password")
            self.authorized = True
            return None
        self.authorized = True
        return None

    async def get_me(self):
        class Me:
            premium = True
            id = 5
        return Me()


def test_finish_sign_in(tmp: Path) -> None:
    pending = {"stage": "code", "phone": "+10000000000", "phone_code_hash": "hash", "delivery": "SentCodeTypeApp"}
    saved = []

    def save(data, bucket=saved):
        bucket.append(dict(data))
        login_phone.save_pending(tmp / "pending.json", data)

    event, new_pending, extra = asyncio.run(login_phone.finish_sign_in(
        FakeClient(authorized=True), pending, CODE_SECRET, "", save))
    check("вже увійшли: код не чіпаємо", event == "already_authorized" and new_pending is None and extra.get("premium") is True and not saved)

    saved.clear()
    client = FakeClient(need_password=True)
    event, new_pending, _extra = asyncio.run(login_phone.finish_sign_in(client, dict(pending), CODE_SECRET, "", save))
    blob = json.dumps(saved, ensure_ascii=False)
    check("код прийнято, пароль ще потрібен", event == "password_needed" and new_pending["stage"] == "password")
    check("код не записано у стан", CODE_SECRET not in blob and (tmp / "pending.json").read_text(encoding="utf-8").find(CODE_SECRET) < 0)

    saved.clear()
    client = FakeClient(need_password=True)
    event, new_pending, extra = asyncio.run(login_phone.finish_sign_in(
        client, dict(pending), CODE_SECRET, "right", save))
    check("код і пароль за один крок", event == "authorized" and new_pending is None and extra.get("premium") is True)
    check("було два sign_in", len(client.calls) == 2 and "password" in client.calls[1])

    client = FakeClient(need_password=False)
    event, new_pending, _extra = asyncio.run(login_phone.finish_sign_in(client, dict(pending), CODE_SECRET, "", save))
    check("без 2FA достатньо коду", event == "authorized" and new_pending is None and len(client.calls) == 1)

    client = FakeClient()
    event, _pending, _extra = asyncio.run(login_phone.finish_sign_in(
        client, {"stage": "password", "phone": "+10000000000", "phone_code_hash": "hash"}, "", "right", save))
    check("другий крок лише паролем", event == "authorized" and client.calls == [{"password": "right"}])

    client = FakeClient()
    event, _pending, _extra = asyncio.run(login_phone.finish_sign_in(
        client, {"stage": "password"}, "", "", save))
    check("пароль не передали — до мережі sign_in не дійшло", event == "password_needed" and client.calls == [])

    event, _pending, _extra = asyncio.run(login_phone.finish_sign_in(FakeClient(), {"stage": "code"}, "", "", save))
    check("немає хеша — вхід не готовий", event == "sign_in_not_ready")

    event, _pending, _extra = asyncio.run(login_phone.finish_sign_in(FakeClient(), dict(pending), "", "", save))
    check("немає коду", event == "code_missing")


def test_run_does_not_connect(tmp: Path) -> None:
    write_env(tmp)
    code, out = capture_run("send-code", tmp, {"TELEGRAM_PHONE": PHONE_BAD})
    status = (tmp / "sender.login-status.json").read_text(encoding="utf-8")
    check("битий номер: код 2 і без секрету", code == 2 and "invalid_phone_format" in out and PHONE_BAD not in out and PHONE_BAD not in status)
    check("битий номер не створив сесію", not (tmp / "sender.session").exists())

    code, out = capture_run("send-code", tmp, {})
    check("немає номера", code == 2 and "phone_missing" in out)

    code, out = capture_run("sign-in", tmp, {"TELEGRAM_CODE": CODE_SECRET})
    status = (tmp / "sender.login-status.json").read_text(encoding="utf-8")
    check("вхід без сесії", code == 2 and "session_missing" in out and CODE_SECRET not in out and CODE_SECRET not in status)

    (tmp / "sender.session").write_text("not-a-real-session", encoding="utf-8")
    login_phone.save_pending(tmp / "sender.login-pending.json", {"stage": "password", "phone": "+10000000000", "phone_code_hash": "hash"})
    code, out = capture_run("sign-in", tmp, {})
    check("чекаємо пароль ще до мережі", code == 3 and "password_needed" in out)
    check("файл сесії не підмінили", (tmp / "sender.session").read_text(encoding="utf-8") == "not-a-real-session")


def run_py(directory: Path, args: list, stdin: str = "", env: dict | None = None, timeout: int = 8):
    return subprocess.run(
        [sys.executable, *args],
        cwd=directory,
        input=stdin,
        text=True,
        capture_output=True,
        env=env or clean_env(),
        timeout=timeout,
        check=False,
    )


def test_cli(tmp: Path) -> None:
    for stale in tmp.glob("sender.session*"):
        stale.unlink()
    for stale in tmp.glob("*.login-pending.json"):
        stale.unlink()
    for stale in tmp.glob("*.login-status.json"):
        stale.unlink()
    shutil.copy(ROOT / "login_phone.py", tmp / "login_phone.py")
    shutil.copy(ROOT / "check_account.py", tmp / "check_account.py")
    write_env(tmp, TELEGRAM_API_ID="", TELEGRAM_API_HASH="")
    proc = run_py(tmp, ["check_account.py"])
    combined = proc.stdout + proc.stderr
    check("порожній api_id без трейсбека", proc.returncode == 2 and "Invalid TELEGRAM_API_ID" in combined and "Traceback" not in combined)
    check("порожній api_id не створює сесію", not (tmp / "sender.session").exists())

    write_env(tmp, TELEGRAM_API_HASH="zz")
    proc = run_py(tmp, ["check_account.py"])
    check("битий api_hash", proc.returncode == 2 and "Invalid TELEGRAM_API_HASH" in proc.stdout and "Traceback" not in proc.stderr)

    write_env(tmp, TELEGRAM_SESSION_NAME="customname")
    proc = run_py(tmp, ["check_account.py"], env=clean_env(TELEGRAM_API_ID="", TELEGRAM_SESSION_NAME="sender"))
    check("немає файла сесії", proc.returncode == 0 and "authorized=false" in proc.stdout and "session=missing" in proc.stdout)
    check("перевірка не створює сесію і не бере ім'я з оточення", not (tmp / "customname.session").exists() and not (tmp / "sender.session").exists())

    write_env(tmp)
    proc = run_py(tmp, ["login_phone.py", "--send-code"], stdin=json.dumps({"TELEGRAM_PHONE": PHONE_BAD}))
    combined = proc.stdout + proc.stderr
    check("stdin JSON: битий номер не світиться", proc.returncode == 2 and "invalid_phone_format" in combined and PHONE_BAD not in combined and "Traceback" not in combined)

    proc = run_py(tmp, ["login_phone.py", "--sign-in"], stdin=json.dumps({"TELEGRAM_CODE": CODE_SECRET, "TELEGRAM_2FA_PASSWORD": PASSWORD_SECRET}))
    combined = proc.stdout + proc.stderr
    check("stdin JSON: код і пароль не світяться", proc.returncode == 2 and "session_missing" in combined and CODE_SECRET not in combined and PASSWORD_SECRET not in combined)

    write_env(tmp, TELEGRAM_API_ID="")
    proc = run_py(tmp, ["login_phone.py", "--send-code"], env=clean_env(TELEGRAM_PHONE=PHONE_BAD))
    combined = proc.stdout + proc.stderr
    check("битий api_id раніше за номер", proc.returncode != 0 and "Invalid TELEGRAM_API_ID" in combined and PHONE_BAD not in combined and "Traceback" not in combined)

    proc = run_py(tmp, ["login_phone.py", "--login", "--send-code"])
    check("два режими одразу", proc.returncode == 2)
    proc = run_py(tmp, ["login_phone.py", "--resend"])
    check("--resend сам по собі", proc.returncode == 2)


def test_apply_env_and_install(tmp: Path) -> None:
    for name in ("apply_env.py", "install.sh", ".env.example", "crontab.example"):
        shutil.copy(ROOT / name, tmp / name)
    os.chmod(tmp / "install.sh", 0o755)

    proc = run_py(tmp, ["apply_env.py"], stdin="{")
    check("битий json", proc.returncode == 2 and "invalid json" in proc.stdout and "Traceback" not in proc.stderr)

    secret_id = "424242"
    proc = run_py(
        tmp,
        ["apply_env.py"],
        stdin=json.dumps({
            "TELEGRAM_API_ID": "12",
            "TELEGRAM_API_HASH": "zz",
            "OWNER_ID": OWNER,
            "BRAND": "Агенція",
        }),
    )
    text = (tmp / ".env").read_text(encoding="utf-8")
    combined = proc.stdout + proc.stderr
    api_line_empty = text.startswith("TELEGRAM_API_ID=\n") or "\nTELEGRAM_API_ID=\n" in text
    check("невалідне не записується і не друкується",
          proc.returncode == 2 and "invalid TELEGRAM_API_ID" in proc.stdout
          and "invalid TELEGRAM_API_HASH" in proc.stdout and "ok OWNER_ID" in proc.stdout
          and "12" not in combined and "zz" not in combined and api_line_empty)
    check("валідний owner і назва записані", f"OWNER_ID={OWNER}" in text and "BRAND=Агенція" in text)
    check(".env права 600", stat.S_IMODE((tmp / ".env").stat().st_mode) == 0o600)

    proc = run_py(tmp, ["apply_env.py"], stdin=json.dumps({
        "TELEGRAM_API_ID": secret_id,
        "TELEGRAM_API_HASH": HASH,
    }))
    text = (tmp / ".env").read_text(encoding="utf-8")
    check("повторний запис дописує ключі", proc.returncode == 0 and f"TELEGRAM_API_ID={secret_id}" in text and f"TELEGRAM_API_HASH={HASH}" in text and f"OWNER_ID={OWNER}" in text)
    check("stdout без значень", secret_id not in proc.stdout and HASH not in proc.stdout and "ok TELEGRAM_API_ID" in proc.stdout)

    proc = run_py(tmp, ["apply_env.py"], stdin="{}", env=clean_env())
    text_after = (tmp / ".env").read_text(encoding="utf-8")
    check("порожній повтор нічого не стирає", proc.returncode == 0 and text_after == text and "skip TELEGRAM_API_ID" in proc.stdout)

    env = clean_env(TELEGRAM_SESSION_NAME="sender")
    (tmp / ".env").write_text(
        f"TELEGRAM_API_ID={secret_id}\nTELEGRAM_API_HASH={HASH}\nOWNER_ID={OWNER}\nTELEGRAM_SESSION_NAME=customname\nBRAND=\n",
        encoding="utf-8",
    )
    proc = subprocess.run(["bash", "install.sh", "--status"], cwd=tmp, text=True, capture_output=True, env=env, check=False)
    out = proc.stdout
    check("status код 0", proc.returncode == 0)
    check("status бачить сесію з .env, не з оточення", "session_name=customname" in out and "session=missing" in out)
    check("status не друкує секрети", secret_id not in out and HASH not in out and "api_id=set" in out and "api_hash=set" in out and "owner_id=set" in out)

    bin_dir = tmp / "bin"
    bin_dir.mkdir()
    store = tmp / "cron.capture"
    (bin_dir / "crontab").write_text(
        "#!/bin/bash\n"
        f'store="{store}"\n'
        'if [ "${1:-}" = "-l" ]; then\n'
        '  if [ -s "$store" ]; then cat "$store"; exit 0; fi\n'
        "  exit 1\n"
        "fi\n"
        'cat "$1" > "$store.tmp" && mv "$store.tmp" "$store"\n'  # як справжній crontab: без гонки з «crontab -l |»
        "exit 0\n",
        encoding="utf-8",
    )
    os.chmod(bin_dir / "crontab", 0o755)
    store.write_text("7 * * * * bash /root/broadcast/join_step.sh # tg-join-temp\n", encoding="utf-8")
    cron_env = dict(env)
    cron_env["PATH"] = str(bin_dir) + os.pathsep + env["PATH"]
    proc = subprocess.run(["bash", "install.sh", "--cron"], cwd=tmp, text=True, capture_output=True, env=cron_env, check=False)
    captured = store.read_text(encoding="utf-8")
    check("cron попереджає про ім'я сесії з .env", proc.returncode == 0 and "customname.session" in proc.stdout)
    check("cron лишає join_step і ставить 5 рядків розкладу",
          captured.count("# tg-broadcast-kit") == 5 and "# tg-join-temp" in captured and "DIR" not in captured)
    for schedule in ("0 */2 * * *", "3-58/5 * * * *", "15 * * * *", "45 1 * * *", "5 11 * * 1"):
        check(f"розклад {schedule}", schedule in captured)
    proc = subprocess.run(["bash", "install.sh", "--cron"], cwd=tmp, text=True, capture_output=True, env=cron_env, check=False)
    captured = store.read_text(encoding="utf-8")
    check("повторний --cron не дублює рядки", proc.returncode == 0 and captured.count("# tg-broadcast-kit") == 5 and captured.count("# tg-join-temp") == 1)
    test_several_accounts(tmp, store, cron_env)


def test_several_accounts(tmp: Path, store: Path, cron_env: dict) -> None:
    """Кілька акаунтів на одному сервері (/root/broadcast, /root/broadcast-2): кожна папка
    чіпає лише свої рядки розкладу, свій рядок вступу в групи і бачить лише свій прогін."""
    first, second = tmp / "srv" / "broadcast", tmp / "srv" / "broadcast-2"
    for d in (first, second):
        d.mkdir(parents=True)
        for name in ("install.sh", "crontab.example", "join_step.sh", "common.py"):
            shutil.copy(ROOT / name, d / name)
        (d / ".env").write_text((tmp / ".env").read_text(encoding="utf-8"), encoding="utf-8")
    run = lambda d, *a: subprocess.run(["bash", *a], cwd=d, text=True, capture_output=True, env=cron_env, check=False)
    mine = lambda d: [l for l in store.read_text(encoding="utf-8").splitlines() if f"{d}/" in l]

    run(first, "install.sh", "--cron")
    store.write_text(store.read_text(encoding="utf-8")
                     + f"7 * * * * bash {first}/join_step.sh # tg-join-temp\n"
                     + f"7 * * * * bash {second}/join_step.sh # tg-join-temp\n"
                     + f"3-58/5 * * * * cd {first} && flock -n {first}/session.lock timeout 120 {first}/venv/bin/python lead_reply.py --commands # tg-join-temp\n"
                     + f"3-58/5 * * * * cd {second} && flock -n {second}/session.lock timeout 120 {second}/venv/bin/python lead_reply.py --commands # tg-join-temp\n",
                     encoding="utf-8")
    proc = run(second, "install.sh", "--cron")
    a, b = mine(first), mine(second)
    check("другий акаунт: свої 5 рядків, перший цілий",
          proc.returncode == 0 and sum("# tg-broadcast-kit" in l for l in a) == 5
          and sum("# tg-broadcast-kit" in l for l in b) == 5)
    check("другий акаунт: прогін зсунутий на :40", any(l.startswith("40 0-23/2 * * * ") and "broadcast.py" in l for l in b))
    run(first, "install.sh", "--cron")
    check("повторний --cron першого не чіпає другий", mine(second) == b and len(mine(first)) == len(a))

    # Четвертий акаунт не збігається з першим (:00), номер з нулем не ламає арифметику.
    fourth = tmp / "srv" / "broadcast-04"
    fourth.mkdir()
    for name in ("install.sh", "crontab.example"):
        shutil.copy(ROOT / name, fourth / name)
    (fourth / ".env").write_text((tmp / ".env").read_text(encoding="utf-8"), encoding="utf-8")
    proc = run(fourth, "install.sh", "--cron")
    check("четвертий акаунт: прогін о :20 парних", proc.returncode == 0
          and any(l.startswith("20 0-23/2 * * * ") and "broadcast.py" in l for l in mine(fourth))
          and mine(second) == b)

    # join_step другого акаунта, коли список пройдено, прибирає лише СВІЙ рядок вступу.
    fake = second / "venv" / "bin"
    fake.mkdir(parents=True)
    (fake / "python").write_text("#!/bin/bash\necho 'СПИСОК ПРОЙДЕНО ПОВНІСТЮ'\n", encoding="utf-8")
    os.chmod(fake / "python", 0o755)
    (second / "leads_seen.json").write_text("{}", encoding="utf-8")
    proc = run(second, "join_step.sh")
    cron = store.read_text(encoding="utf-8")
    check("join_step прибирає лише свої рядки вступу й команд під час вступу",
          proc.returncode == 0 and f"{second}/join_step.sh" not in cron and f"{second}/venv/bin/python lead_reply.py --commands" not in cron
          and f"{first}/join_step.sh # tg-join-temp" in cron and f"{first}/venv/bin/python lead_reply.py --commands" in cron, cron)
    # і навпаки: /root/broadcast/ — префікс /root/broadcast-2/ без слеша; перший не має стерти рядки другого
    store.write_text(cron + f"7 * * * * bash {second}/join_step.sh # tg-join-temp\n", encoding="utf-8")
    fake1 = first / "venv" / "bin"
    fake1.mkdir(parents=True, exist_ok=True)
    shutil.copy(fake / "python", fake1 / "python")
    (first / "leads_seen.json").write_text("{}", encoding="utf-8")
    before = mine(second)
    proc = run(first, "join_step.sh")
    cron2 = store.read_text(encoding="utf-8")
    check("join_step першого не чіпає рядки другого", proc.returncode == 0 and "# tg-join-temp" in cron2
          and f"{first}/join_step.sh" not in cron2 and f"{second}/join_step.sh # tg-join-temp" in cron2
          and mine(second) == before, cron2)

    # Прогін розсилки другого акаунта не «займає» перший.
    if not Path("/proc/self/cwd").exists():
        print("skip  прогін по папках (нема /proc)")
        return
    (fake / "python").write_text("#!/bin/bash\nsleep 30\n", encoding="utf-8")
    proc = subprocess.Popen(["venv/bin/python", "broadcast.py"], cwd=second)
    try:
        import time
        time.sleep(0.5)
        seen = lambda d: subprocess.run([sys.executable, "-c", "import common; print(common.broadcast_running())"],
                                        cwd=d, text=True, capture_output=True).stdout.strip()
        check("прогін бачить лише своя папка", seen(second) == "True" and seen(first) == "False")
        st = lambda d: run(d, "install.sh", "--status").stdout
        check("status: прогін лише у своїй папці",
              "broadcast_running=yes" in st(second) and "broadcast_running=no" in st(first))
    finally:
        proc.kill()
        proc.wait()


def test_bash_syntax() -> None:
    for name in ("install.sh", "setup.sh", "join_step.sh"):
        proc = subprocess.run(["bash", "-n", str(ROOT / name)], check=False)
        check(f"bash -n {name}", proc.returncode == 0)
    # «перевірити» має впізнаватись і в C-локалі сервера (кирилиця в [..] там ламається — аудит 28.11)
    import re as _re
    rx = _re.search(r'\$c =~ (\^\(перев[^ ]*\)) \]\] && return 1', (ROOT / "setup.sh").read_text(encoding="utf-8")).group(1)
    for word in ("перевірити", "Перевірити", "проверить", "перевирити", "check"):
        proc = subprocess.run(["bash", "-c", f'c="$1"; [[ $c =~ {rx} ]]', "_", word],
                              env={**clean_env(), "LC_ALL": "C"}, check=False)
        check(f"C-локаль: «{word}» = перевірити", proc.returncode == 0)


def test_unsupported_delivery() -> None:
    from telethon.tl import types as tl
    sent = tl.auth.SentCode(type=tl.auth.SentCodeTypeSetUpEmailRequired(), phone_code_hash="h")

    async def fake(_req):
        return sent
    event, pending, _ = asyncio.run(login_phone._send_login_code(fake, 1, HASH, "+380670000000"))
    check("непідтримана доставка: стан коду не пишемо", event == "unsupported_delivery" and pending is None)


def test_owner_messages() -> None:
    """Повідомлення учню в особисті називають номер акаунта (папка) і його ім'я (сирий/139 курсу)."""
    import common
    import wizard_check
    saved = common.BASE_DIR, common.BRAND
    try:
        common.BRAND = "@acc"
        for d, n in (("/root/broadcast", 1), ("/root/broadcast-2", 2), ("/root/broadcast-03", 3), ("/x/broadcast-old", 1)):
            common.BASE_DIR = d
            assert common.label() == f"Акаунт {n} (@acc)", (d, common.label())
        common.BASE_DIR = "/root/broadcast-2"
        for mode in ("joining", "running", "done"):
            assert "Акаунт 2 (@acc)" in wizard_check.MESSAGES[mode](), mode
        with tempfile.TemporaryDirectory() as d:
            common.BASE_DIR = os.path.join(d, "broadcast-2")
            os.mkdir(common.BASE_DIR)
            assert "4 годин" in wizard_check.MESSAGES["joining"]()
            Path(common.BASE_DIR, "join.log").write_text("СПИСОК ПРОЙДЕНО ПОВНІСТЮ\n", encoding="utf-8")
            assert "Вступ у групи пройдено" in wizard_check.MESSAGES["joining"](), "список пройдено — не обіцяти 4 години"
            stop = Path(common.BASE_DIR, "join.stop"); stop.touch()
            soon = time.time() + 1800   # join_step.sh: час зміни join.stop = коли пробувати знову
            os.utime(stop, (soon, soon))
            text = wizard_check.MESSAGES["joining"]()
            assert "паузу" in text and "через 1 год" in text, text
            os.utime(stop, (soon + 86400, soon + 86400))
            assert "через добу" in wizard_check.MESSAGES["joining"](), "PeerFlood — доба"
            os.utime(stop, (soon - 7200, soon - 7200))
            assert "паузу" not in wizard_check.MESSAGES["joining"](), "пауза минула (і старий join.stop від старого коду) — вже не пауза"
        common.BASE_DIR = "/root/broadcast-2"
        from datetime import datetime
        tpl = Path(ROOT, "crontab.example").read_text(encoding="utf-8").splitlines()[0]   # справжній рядок розсилки
        cron = "\n".join(m + tpl.replace("DIR", d)[len("0 */2"):] for m, d in (
            ("0 */2", "/root/broadcast"), ("40 0-23/2", "/root/broadcast-2"), ("20 1-23/2", "/root/broadcast-3")))
        at = datetime(2026, 11, 27, 13, 50)   # непарна година
        for d, want in (("/root/broadcast", "приблизно через 10 хв"), ("/root/broadcast-2", "приблизно через 50 хв"),
                        ("/root/broadcast-3", "приблизно через 1 год 30 хв")):
            common.BASE_DIR = d
            assert common.next_post(cron, at) == want, (d, common.next_post(cron, at))
        common.BASE_DIR = "/root/broadcast-4"
        assert common.next_post(cron, at) == "протягом 2 годин", "нема рядка — загальна фраза"
        common.BASE_DIR = "/root/broadcast-2"
    finally:
        common.BASE_DIR, common.BRAND = saved
    print("ok owner messages")


def test_join_pause() -> None:
    """join_step.sh чекає стільки, скільки просить Telegram (FloodWait), а не завжди добу (кейс Руслана, сирий/143)."""
    with tempfile.TemporaryDirectory() as d:
        shutil.copy(ROOT / "join_step.sh", d)
        os.makedirs(f"{d}/venv/bin")
        fake = Path(d, "venv/bin/python")
        fake.write_text('#!/bin/bash\necho call >> calls.txt\n'
                        'echo "Вступ у групи зупинено: FloodWait 600 с"; echo "ПАУЗА 600"\n', encoding="utf-8")
        fake.chmod(0o755)
        run = lambda: subprocess.run(["bash", f"{d}/join_step.sh"], cwd=d, capture_output=True, timeout=30)
        t0 = time.time(); run()
        wait = os.path.getmtime(f"{d}/join.stop") - t0
        assert 590 <= wait <= 610, wait
        run()
        assert Path(d, "calls.txt").read_text().count("call") == 1, "під час паузи вступ не запускається"
        os.utime(f"{d}/join.stop", (t0 - 1, t0 - 1))
        run()
        assert Path(d, "calls.txt").read_text().count("call") == 2, "пауза минула — пробує знову"
        fake.write_text('#!/bin/bash\necho "Вступ у групи зупинено: PeerFlood"\n', encoding="utf-8")
        os.utime(f"{d}/join.stop", (t0 - 1, t0 - 1))
        t0 = time.time(); run()
        assert 86390 <= os.path.getmtime(f"{d}/join.stop") - t0 <= 86410, "без ПАУЗА — доба"
    print("ok join pause")


def test_qr_login() -> None:
    """Вхід QR-кодом, коли Telegram не доставляє код (сирий/145 курсу): оновлює код, питає 2FA, здається за 10 спроб."""
    import io
    out = io.StringIO()
    login_phone.show_qr("tg://login?token=AAAA", out=out)
    assert "\033[30;107m▀" in out.getvalue() and "Підключити пристрій" in out.getvalue(), "чорні модулі на білому тлі"

    from telethon import errors as terr, types as ttypes

    class QR:
        def __init__(self, script, recreate=None):
            self.script, self.recreated, self.url, self._resp = list(script), 0, "tg://login?token=x", None
            self.on_recreate = recreate
        async def wait(self, timeout=None):
            step = self.script.pop(0)
            if step: raise step
        async def recreate(self):
            self.recreated += 1
            if isinstance(self.on_recreate, Exception): raise self.on_recreate
            self._resp = self.on_recreate

    class Client:
        def __init__(self, qr, bad_passwords=0, export_error=None):
            self.qr, self.password, self.bad, self.export_error = qr, None, bad_passwords, export_error
        async def qr_login(self):
            if self.export_error: raise self.export_error
            return self.qr
        async def sign_in(self, password=None):
            if self.bad:
                self.bad -= 1
                raise terr.PasswordHashInvalidError(None)
            self.password = password

    real_show, real_hidden = login_phone.show_qr, login_phone.hidden
    login_phone.show_qr = lambda url, out=None: None
    async def fake_hidden(prompt): return PASSWORD_SECRET
    login_phone.hidden = fake_hidden
    run = lambda c: asyncio.run(login_phone.qr_login(c))
    pw = lambda: SessionPasswordNeededError(None)
    try:
        qr = QR([asyncio.TimeoutError(), None])
        assert run(Client(qr)) is True and qr.recreated == 1, "протух — новий код"
        c = Client(QR([pw()]))
        assert run(c) is True and c.password == PASSWORD_SECRET, "2FA після сканування"
        assert run(Client(QR([asyncio.TimeoutError()] * 10))) is False, "5 хвилин — здаємось"
        # скан в останню секунду: wait уже здався, а новий експорт каже «вхід відбувся»
        assert run(Client(QR([asyncio.TimeoutError()], recreate=ttypes.auth.LoginTokenSuccess(authorization=None)))) is True
        c = Client(QR([asyncio.TimeoutError()], recreate=pw()))
        assert run(c) is True and c.password == PASSWORD_SECRET, "останню секунду + 2FA — питаємо пароль"
        c = Client(QR([pw()]), bad_passwords=2)
        assert run(c) is True and c.password == PASSWORD_SECRET, "двічі помилився паролем — третя спроба"
        assert run(Client(QR([pw()]), bad_passwords=3)) is False, "тричі не той — вихід, а не цикл"
        c = Client(None, export_error=pw())
        assert run(c) is True and c.password == PASSWORD_SECRET, "повторний запуск: QR уже відскановано, лишився пароль"
    finally:
        login_phone.show_qr, login_phone.hidden = real_show, real_hidden
    assert login_phone.main(["--qr", "--login"]) == 2, "один режим"
    print("ok qr login")


def test_login_flow() -> None:
    """--login (аудит майстра 28.11): номер без «+», код з помилкою, хмарний пароль з помилкою, невідома доставка → QR."""
    import contextlib, io
    from telethon import errors as terr, types as ttypes

    class Fake:
        delivery = ttypes.auth.SentCodeTypeApp(length=5)
        def __init__(self, *a, **kw): self.codes, self.passwords, self.phone = [], [], None
        async def connect(self): pass
        async def is_user_authorized(self): return False
        async def disconnect(self): pass
        async def __call__(self, req):
            self.phone = req.phone_number
            return ttypes.auth.SentCode(type=Fake.delivery, phone_code_hash="h")
        async def sign_in(self, phone=None, code=None, phone_code_hash=None, password=None):
            if password is not None:
                self.passwords.append(password)
                if len(self.passwords) == 1: raise terr.PasswordHashInvalidError(None)
                return
            self.codes.append(code)
            if code == "11111": raise terr.PhoneCodeInvalidError(None)
            raise terr.SessionPasswordNeededError(None)
        async def get_me(self): return type("Me", (), {"premium": True})()

    answers = []
    async def fake_input(prompt): return answers.pop(0)
    made = []
    real = (login_phone.TelegramClient, login_phone.hidden, login_phone.visible, login_phone.qr_login)
    login_phone.TelegramClient = lambda *a, **kw: made.append(Fake()) or made[-1]
    login_phone.hidden = login_phone.visible = fake_input
    try:
        with tempfile.TemporaryDirectory() as d:
            write_env(Path(d))
            answers[:] = ["код", "380501234567", "11111", "22222", "bad", "good"]
            with contextlib.redirect_stdout(io.StringIO()):
                rc = asyncio.run(login_phone.run(mode="login", base=Path(d)))
            c = made[-1]
            check("номер без плюса — плюс додано", c.phone == "+380501234567")
            check("код з помилкою — друга спроба без нового коду", c.codes == ["11111", "22222"])
            check("пароль з помилкою — друга спроба", rc == 0 and c.passwords == ["bad", "good"])
            Fake.delivery = ttypes.auth.SentCodeTypeEmailCode(apple_signin_allowed=False, google_signin_allowed=False,
                                                             email_pattern="a***@b", length=6)
            async def fake_qr(client): return True
            login_phone.qr_login = fake_qr
            answers[:] = ["код", "+380501234567"]
            with contextlib.redirect_stdout(io.StringIO()):
                rc = asyncio.run(login_phone.run(mode="login", base=Path(d)))
            check("доставка, яку майстер не вміє, — одразу QR, а не вихід", rc == 0 and made[-1].codes == [])
            answers[:] = [""]
            with contextlib.redirect_stdout(io.StringIO()):
                rc = asyncio.run(login_phone.run(mode="login", base=Path(d)))
            check("Enter на першому питанні — QR без номера і коду", rc == 0 and made[-1].phone is None)
    finally:
        login_phone.TelegramClient, login_phone.hidden, login_phone.visible, login_phone.qr_login = real


def test_owner_tools() -> None:
    """Ідеї 1–2 (сирий/151): «старт» дає id власника; «статус/пауза/продовжити» з особистих."""
    import common
    import lead_reply
    import wizard_check
    from datetime import datetime, timezone
    from telethon.tl.types import User

    def user(uid, name, bot=False, is_self=False, username=None):
        return User(id=uid, first_name=name, bot=bot, is_self=is_self, username=username)

    class Msg:
        n = 0
        def __init__(self, text, out=False):
            Msg.n += 1
            self.id, self.message, self.out, self.date = Msg.n, text, out, datetime.now(timezone.utc)

    class Dialog:
        def __init__(self, entity, msg, unread=0):
            self.entity, self.message, self.unread_count = entity, msg, unread
            self.dialog = type("D", (), {"read_inbox_max_id": 0})()

    class Client:
        def __init__(self, dialogs, history=None):
            self.dialogs, self.history, self.sent, self.read, self.read_max = dialogs, history or [], [], 0, None
        async def get_me(self): return user(1, "acc", is_self=True)
        async def iter_dialogs_gen(self, limit):
            for d in self.dialogs[:limit]: yield d   # як Telegram: limit = лише найсвіжіші чати
        def iter_dialogs(self, limit=None): return self.iter_dialogs_gen(limit)
        async def get_messages(self, e, limit=None, min_id=0): return list(reversed(self.history))[:limit]
        async def send_message(self, e, text): self.sent.append(text)
        async def send_read_acknowledge(self, e, max_id=None): self.read, self.read_max = self.read + 1, max_id
        async def connect(self): pass
        async def disconnect(self): pass

    real = (common.client, common.cleanup, common.OWNER, common.BASE_DIR, common.PAUSE)
    try:
        cl = Client([Dialog(user(5, "Лід"), Msg("привіт")), Dialog(user(7, "Bot", bot=True), Msg("старт")),
                     Dialog(user(9, "Макс", username="max"), Msg(" Старт! "))])
        common.client, common.cleanup = (lambda tag: (cl, None)), (lambda cp: None)
        import contextlib, io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = asyncio.run(wizard_check.main("find_owner"))
        check("«старт» від особистого — id і ім'я, боти й ліди ні", rc == 0 and buf.getvalue().strip() == "9\tМакс (@max)")
        cl.dialogs = [Dialog(user(5, "Лід"), Msg("привіт"))]
        with contextlib.redirect_stdout(io.StringIO()):
            check("нема «старт» — 1", asyncio.run(wizard_check.main("find_owner")) == 1)
        # Кейс учня 06.12: Telegram скасував вхід, а майстер нескінченно писав «Немає зв'язку з Telegram».
        from telethon.errors import AuthKeyUnregisteredError
        async def dead(*a, **kw): raise AuthKeyUnregisteredError(request=None)
        cl.get_messages = dead
        with contextlib.redirect_stdout(io.StringIO()):
            check("сесію скасовано посеред перевірки — 5, не «нема зв'язку» (3)", asyncio.run(wizard_check.main("saved")) == 5)
        cl.get_me = lambda: asyncio.sleep(0, None)   # так Telethon get_me() відповідає на скасований вхід
        with contextlib.redirect_stdout(io.StringIO()):
            check("сесія вже не увійдена — 5", asyncio.run(wizard_check.main("owner")) == 5)
        del cl.get_messages, cl.get_me

        with tempfile.TemporaryDirectory() as root:
            # сирий/153: «аналіз» по ВСІХ акаунтах сервера; акаунт 1 розсилає, акаунт 2 ще вступає
            a1, a2 = os.path.join(root, "broadcast"), os.path.join(root, "broadcast-2")
            for d, brand in ((a1, "@acc1"), (a2, "@acc2")):
                os.makedirs(d)
                Path(d, ".env").write_text(f"BRAND={brand}\nTELEGRAM_TARGET_GROUPS=@g1,@g2,@g3\n", encoding="utf-8")
            os.makedirs(os.path.join(root, "broadcast-old"))   # не акаунт: нема .env і не та назва
            common.BASE_DIR, common.PAUSE, common.OWNER = a1, os.path.join(a1, "paused"), 9
            today = datetime.now().strftime("%Y-%m-%d")
            Path(a1, "cron.log").write_text(f"{today} 14:00:01 INFO === ФІНІШ | варіант: A | надіслано: 76 | помилок: 5 | усього: 81 | у вікні: 0 ===\n", encoding="utf-8")
            Path(a1, "joined_done.txt").write_text("@g1\n@g2\n@g3\n", encoding="utf-8")
            Path(a1, "spamcheck.log").write_text("27.11 acc1: ОБМЕЖЕННЯ | x\n28.11 acc1: чисто | Good news\nacc1: @SpamBot не відповів — перевірку пропускаю\n", encoding="utf-8")
            Path(a2, "joined_done.txt").write_text("@g1\n@g2\n", encoding="utf-8")
            Path(a2, "join.log").write_text("acc2: у списку 3\n  [1] ВСТУПИВ -> @g1\n  [2] заявка на модерацію -> @g2\n", encoding="utf-8")
            cron = (f"0 */2 * * * cd {a1} && flock -n {a1}/session.lock timeout 7000 {a1}/venv/bin/python broadcast.py # tg-broadcast-kit\n"
                    f"27 * * * * bash {a2}/join_step.sh # tg-join-temp\n")
            real_report = common.server_report
            common.server_report = lambda parts=common.PARTS: real_report(parts, cron=cron)
            check("акаунти сервера — лише broadcast і broadcast-N з .env, по номеру", common.account_dirs() == [a1, a2])
            lead_reply.DRY = False
            owner = user(9, "Макс")
            cl = Client([Dialog(owner, Msg("пауза"), unread=2)], history=[Msg("пауза"), Msg("Аналіз!")])
            asyncio.run(lead_reply.owner_commands(cl))
            check("«пауза» — на всіх акаунтах сервера", all(os.path.exists(os.path.join(d, "paused")) for d in (a1, a2)) and "паузу" in cl.sent[0])
            r = cl.sent[1]
            check("«аналіз» — обидва акаунти, пауза, остання розсилка, сьогодні, @SpamBot",
                  "акаунтів 2" in r and "Акаунт 1 (" in r and "Акаунт 2 (@acc2)" in r and "на паузі" in r and "76 з 81" in r
                  and "Сьогодні розсилок: 1, постів: 76" in r and "@SpamBot: чисто (перевірка 28.11)" in r and cl.read == 1, r)
            check("«аналіз» — акаунт, що вступає: прогрес, заявки, розсилка ще не ввімкнена",
                  "пройдено 2 з 3 (вступив 1, заявки на модерацію 1, нема групи 0). Вступає далі" in r
                  and "увімкнеться сама, коли акаунт вступить" in r, r)
            Path(a2, "join.stop").touch(); os.utime(Path(a2, "join.stop"), (time.time() + 7200,) * 2)
            cl = Client([Dialog(owner, Msg("розклад"), unread=1)], history=[Msg("групи"), Msg("розклад"), Msg("команди")])
            asyncio.run(lead_reply.owner_commands(cl))
            check("«групи» — пауза від Telegram у вступі, без розкладу", "Telegram попросив паузу" in cl.sent[0] and "Розклад" not in cl.sent[0], cl.sent[0])
            check("«розклад» — хвилина і парні години, без груп", "о :00 (парні години)" in cl.sent[1] and "Групи" not in cl.sent[1], cl.sent[1])
            check("«команди» — список команд", cl.sent[2] == common.HELP)
            cl = Client([Dialog(owner, Msg("пауза"), unread=1)], history=[Msg("продовжити"), Msg("🚀 пішла", out=True), Msg("⚠️", out=True)])
            asyncio.run(lead_reply.owner_commands(cl))
            check("команду після неї не витісняють наші ж повідомлення (🚀, тривоги); «продовжити» — усі акаунти",
                  not any(os.path.exists(os.path.join(d, "paused")) for d in (a1, a2)) and "наступна" in cl.sent[0], cl.sent)
            # лід — ПЕРЕД власником: після чату власника обхід зупиняється, інакше перевірка нічого б не ловила
            cl = Client([Dialog(user(5, "Лід"), Msg("статус"), unread=1), Dialog(owner, Msg("x"), unread=1)],
                        history=[Msg("статус")])
            asyncio.run(lead_reply.owner_commands(cl))
            check("ліду не відповідаємо", len(cl.sent) == 1)
            cl = Client([Dialog(user(5, "Лід"), Msg("статус"), unread=1), Dialog(owner, Msg("аналіз"), unread=0)],
                        history=[Msg("аналіз")])
            asyncio.run(lead_reply.owner_commands(cl))
            check("у власника нема непрочитаного — нічого не шле і не позначає", cl.sent == [] and cl.read == 0, cl.sent)
            cl = Client([Dialog(owner, Msg("старт"), unread=1)], history=[Msg("старт")])
            asyncio.run(lead_reply.owner_commands(cl))
            check("«старт» з кроку 4 — не команда", cl.sent == [])
            # Після вступу у 81 групу чат власника за хвилини тоне нижче 40-го (групи пишуть безперервно):
            # з limit=40 команда лишалась без відповіді назавжди, хоча під час вступу (20 груп) усе працювало.
            busy = [Dialog(type("Chat", (), {"id": 1000 + i})(), Msg("реклама")) for i in range(60)]
            cmd = Msg("АНАЛІЗ")
            cl = Client([Dialog(user(5, "Лід"), Msg("аналіз"), unread=1)] + busy + [Dialog(owner, cmd, unread=1)], history=[cmd])
            asyncio.run(lead_reply.owner_commands(cl))
            check("чат власника нижче 40-го (акаунт у 81 групі) — команду бачить і відповідає один раз",
                  len(cl.sent) == 1 and "акаунтів 2" in cl.sent[0], cl.sent)
            check("прочитаним позначає до id обробленого повідомлення (не «все»: нова команда між читанням і позначкою не загубиться)",
                  cl.read == 1 and cl.read_max == cmd.id, cl.read_max)
            # --commands (крон під час вступу): без leads_seen.json, лідів не чіпає
            cl = Client([Dialog(owner, Msg("групи"), unread=1), Dialog(user(5, "Лід"), Msg("привіт"))], history=[Msg("групи")])
            real_state, real_running = lead_reply.STATE, common.broadcast_running
            lead_reply.STATE, lead_reply.CMDS_ONLY, common.broadcast_running = os.path.join(a2, "leads_seen.json"), True, (lambda: False)
            common.client = lambda tag: (cl, None)
            try:
                asyncio.run(lead_reply.main())
            finally:
                lead_reply.STATE, lead_reply.CMDS_ONLY, common.broadcast_running = real_state, False, real_running
                common.server_report = real_report
            check("--commands: відповідає на команду, лідів не рахує", len(cl.sent) == 1 and "Групи" in cl.sent[0]
                  and not os.path.exists(os.path.join(a2, "leads_seen.json")))
    finally:
        common.client, common.cleanup, common.OWNER, common.BASE_DIR, common.PAUSE = real


def test_add_groups() -> None:
    """Команда власника «додати» (сирий/267): теги одним повідомленням → у .env УСІХ готових акаунтів і вступ у них."""
    import common
    import join_groups
    import lead_reply
    from datetime import datetime
    real = common.BASE_DIR, lead_reply.ADDING, os.environ["PATH"]
    with tempfile.TemporaryDirectory() as root:
        dirs = [os.path.join(root, n) for n in ("broadcast", "broadcast-2", "broadcast-3")]
        for d in dirs:
            os.mkdir(d)
            Path(d, ".env").write_text("OWNER_ID=1\nTELEGRAM_TARGET_GROUPS=@Old_one,@old_two\nBRAND=x\n", encoding="utf-8")
            Path(d, "joined_done.txt").write_text("@old_one\n@old_two\n", encoding="utf-8")
        store = Path(root, "cron.txt")   # акаунт 3 майстер ще не довів: у кроні його нема
        store.write_text(f"0 */2 * * * cd {dirs[0]} && flock -n {dirs[0]}/session.lock x broadcast.py # tg-broadcast-kit\n"
                         f"40 0-23/2 * * * cd {dirs[1]} && flock -n {dirs[1]}/session.lock x broadcast.py # tg-broadcast-kit\n", encoding="utf-8")
        bin_ = Path(root, "bin"); bin_.mkdir()
        (bin_ / "crontab").write_text(f'#!/bin/bash\nif [ "$1" = -l ]; then cat {store}; else cat > {store}; fi\n', encoding="utf-8")
        os.chmod(bin_ / "crontab", 0o755)
        os.environ["PATH"] = f"{bin_}:{real[2]}"
        common.BASE_DIR, lead_reply.ADDING = dirs[0], os.path.join(dirs[0], "adding")
        env = lambda d: common.dotenv_values(os.path.join(d, ".env"))["TELEGRAM_TARGET_GROUPS"]
        try:
            tags, bad = common.parse_tags("@new_group\nhttps://t.me/Second_Group/15, t.me/+AbCdEf okay @new_group @xx")
            check("теги: @ і посилання; голе слово, приватне і коротке — ні; без повторів",
                  tags == ["@new_group", "@Second_Group"] and bad == ["t.me/+AbCdEf", "@xx"], (tags, bad))
            check("«додати групи» без тегів — теж чекає теги", "Не бачу тегів" in lead_reply.reply_to("Додати групи")
                  and os.path.exists(lead_reply.ADDING))
            check("«групи» під час очікування — звичайна команда", "📊" in lead_reply.reply_to("групи") and os.path.exists(lead_reply.ADDING))
            check("«ок» під час очікування — не група", "Не бачу тегів" in lead_reply.reply_to("okay thanks") and env(dirs[0]) == "@Old_one,@old_two")
            out = lead_reply.reply_to("@new_group\n@Second_Group\n@OLD_ONE\n@stop_group\nt.me/+secret")
            cron = store.read_text(encoding="utf-8")
            check("додано на обидва готові акаунти, старі на місці; недоведений не чіпаємо",
                  env(dirs[0]) == env(dirs[1]) == "@Old_one,@old_two,@new_group,@Second_Group,@stop_group"
                  and env(dirs[2]) == "@Old_one,@old_two" and dirs[2] not in cron, (env(dirs[0]), cron))
            check("відповідь: що додано, що вже було, що не підійшло",
                  "Додано 3" in out and "(2 з 2)" in out and "Вже були в списку: @OLD_ONE" in out and "t.me/+secret" in out, out)
            check("вступ поставлено кожному готовому акаунту у свою хвилину, розклад цілий",
                  f"7 * * * * bash {dirs[0]}/join_step.sh # tg-join-temp" in cron
                  and f"27 * * * * bash {dirs[1]}/join_step.sh # tg-join-temp" in cron and cron.count("broadcast.py") == 2, cron)
            check("після додавання більше не чекає; .env лише для root, без тимчасових файлів",
                  not os.path.exists(lead_reply.ADDING) and lead_reply.reply_to("@another_group") is None
                  and stat.S_IMODE(os.stat(os.path.join(dirs[1], ".env")).st_mode) == 0o600
                  and sorted(os.listdir(dirs[1])) == [".env", "joined_done.txt"])
            lead_reply.reply_to("додати")
            out = lead_reply.reply_to("@stop")
            check("«@stop» у відповідь на «додати» — група, а не «пауза»",
                  "Додано 1" in out and env(dirs[0]).endswith(",@stop") and not os.path.exists(os.path.join(dirs[0], "paused")), out)
            check("повтор — нічого не додає і не дублює вступ",
                  "Нових груп не додано" in lead_reply.reply_to("додати @new_group") and store.read_text(encoding="utf-8").count("join_step") == 2)
            # минулого разу crontab не записався: наступне «додати» ставить вступ за станом (групи без joined_done)
            store.write_text("\n".join(l for l in store.read_text(encoding="utf-8").splitlines() if "join_step" not in l) + "\n", encoding="utf-8")
            lead_reply.reply_to("додати @new_group")
            check("вступ ставиться за станом списку, не лише для щойно доданих", store.read_text(encoding="utf-8").count("join_step") == 2)
            many = " ".join(f"@group_{i:03d}" for i in range(200))
            out = lead_reply.reply_to("додати " + many)
            check("стеля 150 груп на акаунт", len(env(dirs[0]).split(",")) == common.MAX_GROUPS and "не влізло" in out, out)
            saved = store.read_text(encoding="utf-8")
            (bin_ / "crontab").write_text("#!/bin/bash\necho 'cron down' >&2; exit 1\n", encoding="utf-8")
            try:
                common.add_groups(["@zzz_group"])
                failed = False
            except RuntimeError:
                failed = True
            check("crontab не прочитався — ні .env, ні розклад не чіпаємо", failed and "zzz" not in env(dirs[0]) and store.read_text(encoding="utf-8") == saved)
            # вступ, коли розсилка вже йде: лише стільки груп, щоб закінчити за 5 хв до наступного прогону
            at = datetime(2026, 12, 6, 1, 7)
            check("хвилин до прогону: акаунт 1 о :00 парних", common.minutes_to_post(saved, at, dirs[0]) == 53
                  and common.minutes_to_post(saved, datetime(2026, 12, 6, 1, 59), dirs[1]) == 41)
            Path(dirs[0], "cron.log").write_text("2026-12-06 00:41 ... ФІНІШ | варіант: A | надіслано: 80 | усього: 81\n", encoding="utf-8")
            real_mtp, real_limit = common.minutes_to_post, join_groups.LIMIT
            try:
                common.minutes_to_post = lambda *a, **kw: 4
                import contextlib, io
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    asyncio.run(join_groups.main())
                check("до прогону 4 хв — вступ не починає (не займає замок розсилки)", "замало часу" in buf.getvalue(), buf.getvalue())
            finally:
                common.minutes_to_post, join_groups.LIMIT = real_mtp, real_limit
        finally:
            common.BASE_DIR, lead_reply.ADDING, os.environ["PATH"] = real


def test_lost_account() -> None:
    """Акаунт вилетів (Telegram завершив вхід, get_me() = None): вступ не падає трейсбеком щогодини,
    а учню пише сусідній живий акаунт, раз на добу (сирий/309 курсу: акаунт 1 мовчав понад добу)."""
    import contextlib, fcntl, io
    import common
    import join_groups
    sent, dead = [], set()

    class Me:
        id = 777

    class TG:
        def __init__(self, session, *a, **kw):
            self.session = str(session)
        async def connect(self): pass
        async def disconnect(self): pass
        async def get_me(self):
            return None if os.path.dirname(self.session) in dead else Me()
        async def send_message(self, to, text):
            sent.append((os.path.dirname(self.session), to, text))
        async def get_dialogs(self): pass

    real = (common.BASE_DIR, common.OWNER, common.TOKEN, common.CHAT, common.TelegramClient,
            common.client, common.cleanup, common.BRAND)
    with tempfile.TemporaryDirectory() as root:
        dirs = [os.path.join(root, n) for n in ("broadcast", "broadcast-2", "broadcast-3")]
        for d in dirs:
            os.mkdir(d)
            write_env(Path(d), BRAND="@" + os.path.basename(d))
            Path(d, "sender.session").write_text("x")
        dead.add(dirs[0])
        common.BASE_DIR, common.OWNER, common.TOKEN, common.CHAT = dirs[0], int(OWNER), "", ""
        common.BRAND, common.TelegramClient = "@noir", TG
        common.client = lambda *a, **kw: (TG(os.path.join(dirs[0], "sender")), None)
        common.cleanup = lambda cp: None

        def run() -> str:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                asyncio.run(join_groups.main())
            return buf.getvalue()

        try:
            busy = open(os.path.join(dirs[1], "session.lock"), "a")
            fcntl.flock(busy, fcntl.LOCK_EX | fcntl.LOCK_NB)   # акаунт 2 саме розсилає
            out = run()
            check("вилетів: без трейсбека, пише сусід з вільним замком (3), зайнятого (2) не чіпає",
                  "АКАУНТ ВИЛЕТІВ" in out and len(sent) == 1 and sent[0][0] == dirs[2] and sent[0][1] == int(OWNER), (out, sent))
            check("текст: який акаунт, що робити, номер у меню майстра",
                  "Акаунт 1 (@noir) вилетів" in sent[0][2] and "«перевірити», потім номер 1" in sent[0][2] and "QR" in sent[0][2], sent[0][2])
            run()
            check("наступної години — не дублює (раз на добу)", len(sent) == 1)
            busy.close()
            os.remove(os.path.join(dirs[0], "lost_state.txt"))
            dead.update(dirs[1:])
            out = run()
            check("живих сусідів нема — не вдає, що надіслав; наступна година спробує знову",
                  len(sent) == 1 and not os.path.exists(os.path.join(dirs[0], "lost_state.txt")) and "не надіслана" in out, out)
            dead.difference_update(dirs[1:])
            common.TOKEN, common.CHAT = "bad-token", "1"   # бот впав — пише сусід, без трейсбека
            real_open = common.urllib.request.urlopen
            common.urllib.request.urlopen = lambda *a, **kw: (_ for _ in ()).throw(OSError("HTTP 401"))
            try:
                out = run()
            finally:
                common.urllib.request.urlopen = real_open
            check("бот не надіслав — пише сусід", len(sent) == 2 and "бот не надіслав" in out, (out, sent))
            dead.clear()
            common.BASE_DIR = dirs[1]
            check("номер у тексті — з меню майстра", "номер 2" in common.lost_text("розсилка"))
        finally:
            (common.BASE_DIR, common.OWNER, common.TOKEN, common.CHAT, common.TelegramClient,
             common.client, common.cleanup, common.BRAND) = real
    print("ok lost account")


def main() -> None:
    test_decisions()
    test_owner_tools()
    test_login_flow()
    test_qr_login()
    test_join_pause()
    test_owner_messages()
    test_add_groups()
    test_lost_account()
    test_unsupported_delivery()
    with tempfile.TemporaryDirectory(prefix="kit-noninteractive-") as raw:
        tmp = Path(raw)
        test_phone_and_pending(tmp)
        test_finish_sign_in(tmp)
        test_run_does_not_connect(tmp)
        test_cli(tmp)
        test_apply_env_and_install(tmp)
    test_bash_syntax()
    print("\nНЕІНТЕРАКТИВНІ ПЕРЕВІРКИ ПРОЙШЛИ")


if __name__ == "__main__":
    main()
