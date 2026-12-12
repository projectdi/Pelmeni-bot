#!/usr/bin/env bash
# Установка бота на чистый Ubuntu/Debian-сервер. Запуск от root:
#   curl -fsSL https://raw.githubusercontent.com/projectdi/pelmeni-bot/main/deploy/install.sh | bash
# или, если репозиторий уже скачан:  sudo bash deploy/install.sh
set -euo pipefail

REPO=https://github.com/projectdi/pelmeni-bot
BRANCH=${BRANCH:-main}
DIR=/opt/pelmeni-bot

apt-get update -y
apt-get install -y git python3 python3-venv sqlite3

id pelmeni >/dev/null 2>&1 || useradd --system --home "$DIR" --shell /usr/sbin/nologin pelmeni

if [ -d "$DIR/.git" ]; then
  git -C "$DIR" fetch origin "$BRANCH" && git -C "$DIR" checkout "$BRANCH" && git -C "$DIR" pull --ff-only
else
  git clone -b "$BRANCH" "$REPO" "$DIR"
fi

python3 -m venv "$DIR/venv"
"$DIR/venv/bin/pip" install -q -r "$DIR/requirements.txt"

if [ ! -f "$DIR/.env" ]; then
  cp "$DIR/.env.example" "$DIR/.env"
  echo ">>> Заполни $DIR/.env (TOKEN, ADMIN_CHAT_ID) и запусти скрипт ещё раз"
  exit 1
fi
chmod 600 "$DIR/.env"
chown -R pelmeni:pelmeni "$DIR"

cp "$DIR/deploy/pelmeni-bot.service" /etc/systemd/system/pelmeni-bot.service
# Ежедневная резервная копия базы заказов в 4:00, храним 14 дней
cat > /etc/cron.d/pelmeni-backup <<CRON
0 4 * * * pelmeni mkdir -p $DIR/backups && sqlite3 $DIR/orders.db ".backup $DIR/backups/orders-\$(date +\%F).db" && find $DIR/backups -name '*.db' -mtime +14 -delete
CRON

systemctl daemon-reload
systemctl enable --now pelmeni-bot
systemctl restart pelmeni-bot
sleep 3
systemctl --no-pager status pelmeni-bot | head -5
echo ">>> Готово. Логи: journalctl -u pelmeni-bot -f"
