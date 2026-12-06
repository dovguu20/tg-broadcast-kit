#!/usr/bin/env bash
# Одна партія вступу в групи (крон щогодини, ставить setup.sh). Коли список пройдено —
# вмикає розклад розсилки, пише власнику і лише тоді прибирає себе з крону
# (не вдалось повідомити — спробує ще раз наступної години).
cd "$(dirname "$(readlink -f "$0")")"
umask 077
exec 9>session.lock
if grep -q "ФІНІШ |" cron.log 2>/dev/null; then
  # вступ у групи, додані командою «додати»: розсилка вже йде і може тримати замок до 100 хв —
  # чекаємо її кінця (join_groups.py сам вкладеться до наступного прогону), а не пропускаємо годину
  flock -w 3300 9 || exit 0
else
  flock -n 9 || exit 0   # з акаунтом зараз працює майстер чи інша задача — наступної години
fi
# Telegram зупинив вступ: час зміни join.stop = коли пробувати знову (FloodWait — скільки просить Telegram,
# PeerFlood — добу). Раніше завжди була доба, навіть на FloodWait у кілька хвилин.
if [ -f join.stop ] && [ "$(stat -c %Y join.stop)" -gt "$(date +%s)" ]; then exit 0; fi
# timeout: зависла партія (мережа) інакше назавжди тримала б session.lock, і вступ мовчки стояв би
out=$(KIT_SESSION_LOCKED=1 timeout 3000 venv/bin/python -u join_groups.py 20 2>&1); rc=$?; echo "$out" >> join.log
[ "$rc" = 124 ] && echo "партію зупинено: timeout 3000 с (зависла) — наступна година продовжить" >> join.log
if grep -q "Вступ у групи зупинено" <<<"$out"; then
  p=$(sed -n 's/^ПАУЗА \([0-9][0-9]*\)$/\1/p' <<<"$out" | tail -1)
  touch -d "@$(( $(date +%s) + ${p:-86400} ))" join.stop; exit 0
fi
grep -q "СПИСОК ПРОЙДЕНО ПОВНІСТЮ" <<<"$out" || exit 0
[ -f leads_seen.json ] || venv/bin/python lead_reply.py --seed >> join.log 2>&1
[ -f leads_seen.json ] || { echo "запам'ятати старі чати не вдалось — повторю наступної години" >> join.log; exit 1; }
bash install.sh --cron >> join.log 2>&1 || { echo "install.sh --cron не вдався" >> join.log; exit 1; }
venv/bin/python wizard_check.py done >> join.log 2>&1 || exit 1
# прибираємо лише свої тимчасові рядки (вступ і команди під час вступу): інші акаунти можуть ще вступати
exec 6>/tmp/.tg-broadcast-cron.lock; flock -w 60 6 || true
{ crontab -l 2>/dev/null | awk -v d="$PWD/" '!(index($0, "# tg-join-temp") && index($0, d))' || true; } | crontab -
