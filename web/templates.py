"""HTML страниц веб-формы: главная (ссылка → расшифровка) и живая расшифровка."""

import json
import time
from html import escape
from pathlib import Path

from service.sessions import Session

STYLE = """<style>
body{font:16px/1.5 -apple-system,system-ui,sans-serif;max-width:900px;margin:24px auto;padding:0 16px;color:#222}
input[type=url]{width:100%;padding:10px;font-size:16px;box-sizing:border-box}
button{padding:8px 16px;font-size:15px;cursor:pointer}
.err{color:#b00020}.muted{color:#777;font-size:14px}.row{margin:6px 0}
#text p{margin:0 0 10px}#status{font-weight:600}
</style>"""


def index_page(sessions: list[Session], history: list[Path], error: str | None = None) -> str:
    """Главная: форма запуска, сессии этого запуска сервиса и история файлов.

    Args:
        sessions: сессии, новые первыми.
        history: файлы расшифровок, новые первыми.
        error: текст ошибки формы.

    Returns:
        HTML страницы.
    """
    rows = "".join(
        f'<div class="row"><a href="/t/{escape(s.file.name)}">{escape(s.file.name)}</a> — {escape(s.status)}'
        + (f' <form method="post" action="/sessions/{s.id}/stop" style="display:inline"><button>Остановить</button></form>' if s.active else "")
        + "</div>"
        for s in sessions
    ) or '<p class="muted">Пока ничего не запущено.</p>'
    files = "".join(
        f'<div class="row"><a href="/t/{escape(p.name)}">{escape(p.name)}</a> '
        f'<span class="muted">{time.strftime("%d.%m %H:%M", time.localtime(p.stat().st_mtime))}</span></div>'
        for p in history
    ) or '<p class="muted">Расшифровок пока нет.</p>'
    return f"""<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Расшифровка трансляций</title>{STYLE}</head><body>
<h1>Расшифровка трансляций Телемоста</h1>
<form method="post" action="/sessions">
<p><input type="url" name="url" required placeholder="https://telemost.yandex.ru/live/…" autofocus></p>
<p><label><input type="checkbox" name="speakers" checked> определять, кто говорит</label></p>
<p><button>Начать</button> <span class="muted">трансляция должна быть с доступом «Для всех»</span></p>
{f'<p class="err">{escape(error)}</p>' if error else ""}
</form>
<h2>Сейчас</h2>{rows}
<h2>История</h2>{files}
</body></html>"""


def transcript_page(name: str, session: Session | None, poll_ms: int) -> str:
    """Живая расшифровка: текст обновляется каждые poll_ms, пока сессия идёт.

    Args:
        name: имя файла расшифровки.
        session: сессия или None, если файл из истории.
        poll_ms: период обновления, мс (PAGE_POLL_MS).

    Returns:
        HTML страницы.
    """
    stop = (f'<form method="post" action="/sessions/{session.id}/stop" style="display:inline"><button>Остановить</button></form>'
            if session and session.active else "")
    link = f'<a href="{escape(session.live_url)}" target="_blank">трансляция</a> · ' if session else ""
    return f"""<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{escape(name)}</title>{STYLE}</head><body>
<p><a href="/">← все расшифровки</a></p>
<h1>{escape(name)}</h1>
<p>{link}<span id="status"></span> {stop} <a href="/t/{escape(name)}/raw">скачать .md</a></p>
<div id="text"></div>
<script>
const DATA = {json.dumps(f"/t/{name}/data")}, POLL = {int(poll_ms)};
const box = document.getElementById("text"), st = document.getElementById("status");
const esc = s => s.replace(/[&<>"]/g, c => ({{"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}})[c]);
const md = p => p.startsWith("# ") ? "<h2>" + esc(p.slice(2)) + "</h2>" : "<p>" + esc(p).replace(/\\*\\*(.+?)\\*\\*/g, "<b>$1</b>") + "</p>";
async function load() {{
  const r = await fetch(DATA, {{cache: "no-store"}});
  if (!r.ok) {{ st.textContent = "ошибка " + r.status; return; }}
  const d = await r.json();
  const bottom = window.innerHeight + window.scrollY >= document.body.scrollHeight - 60;
  box.innerHTML = d.text.split(/\\n\\s*\\n/).filter(p => p.trim()).map(md).join("");
  st.textContent = d.status;
  if (bottom) window.scrollTo(0, document.body.scrollHeight);
  if (d.active) setTimeout(load, POLL);
}}
load();
</script>
</body></html>"""
