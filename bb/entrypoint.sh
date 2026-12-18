#!/bin/sh
# Запуск bb-server в контейнере.
# 1. Локальный токен bb = BB_ACCESS_TOKEN из .env: с ним форма ходит в API bb (Authorization: Bearer bbl_<токен>).
# 2. BB_HTTPS_PROXY (необязательно): HTTP-прокси для запросов bb к моделям — нужен, если сервер в стране,
#    откуда Anthropic/OpenAI не принимают запросы (например, в России они отвечают 403).
# 3. После старта: включить bb harness, пропустить мастер первого запуска, обязательный вход для всех остальных
#    (браузер — по коду из `bb access pair`).
set -eu
umask 077
PORT=38886

if [ -z "${BB_ACCESS_TOKEN:-}" ]; then
  echo "не задан BB_ACCESS_TOKEN" >&2
  exit 1
fi
printf '%s\n' "$BB_ACCESS_TOKEN" > "$BB_DATA_DIR/local-access-token"

if [ -n "${BB_HTTPS_PROXY:-}" ]; then
  export HTTPS_PROXY="$BB_HTTPS_PROXY" HTTP_PROXY="$BB_HTTPS_PROXY"
  echo "запросы bb наружу идут через прокси из BB_HTTPS_PROXY"
fi

bb-server --data-dir "$BB_DATA_DIR" --server-bind-host 0.0.0.0 --server-port "$PORT" &
server=$!
trap 'kill -TERM "$server" 2>/dev/null; wait "$server"; exit 0' TERM INT

i=0
until node -e "fetch('http://127.0.0.1:$PORT/health').then(r => process.exit(r.ok ? 0 : 1), () => process.exit(1))"; do
  if ! kill -0 "$server" 2>/dev/null; then
    wait "$server" || exit $?
    exit 1
  fi
  i=$((i + 1))
  if [ "$i" -ge 120 ]; then
    echo "bb-server не ответил за 120 с" >&2
    kill -TERM "$server"
    wait "$server" || true
    exit 1
  fi
  sleep 1
done

# Каждый раз: настройки живут в томе, но так контейнер с пустым томом сразу готов к работе.
bb settings experiment bbHarness true >/dev/null
bb settings experiment serverRoutes true >/dev/null   # без него обязательный вход не действует
node /opt/bb-setup.mjs || echo "не удалось пропустить мастер первого запуска bb" >&2
bb access require-sign-in on >/dev/null
echo "bb готов: bb harness включён, вход в модель — bb-sign-in, в веб-интерфейс — по коду из bb access pair"

wait "$server"
