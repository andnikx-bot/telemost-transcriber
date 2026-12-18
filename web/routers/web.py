"""Роуты веб-формы: только передают вызовы SessionService и отдают страницы. Всё, кроме /health, — по паролю."""

from uuid import uuid4

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse

import templates
from dependencies.auth import require_login
from settings import get_settings

router = APIRouter(dependencies=[Depends(require_login)])
public = APIRouter()


@public.get("/health")
async def health() -> dict[str, str]:
    """Проверка живости (без пароля: ничего не раскрывает).

    Returns:
        {"status": "ok"}.
    """
    return {"status": "ok"}


@router.get("/", response_class=HTMLResponse)
async def index(request: Request) -> HTMLResponse:
    """Главная: форма запуска, сессии и история.

    Args:
        request: запрос; сервис — app.state.sessions.

    Returns:
        HTML.
    """
    sessions = request.app.state.sessions
    return HTMLResponse(templates.index_page(sessions.active(), sessions.history(), get_settings()))


@router.post("/sessions", response_model=None)
async def start(
    request: Request, url: str = Form(...), speakers: bool = Form(False), assistant: bool = Form(False)
) -> HTMLResponse | RedirectResponse:
    """Запускает расшифровку трансляции и открывает её страницу.

    Args:
        request: запрос.
        url: ссылка для зрителей трансляции.
        speakers: определять говорящих (галочка формы).
        assistant: подсказки bb (галочка формы).

    Returns:
        Переход на страницу расшифровки или главная с ошибкой (400).
    """
    sessions = request.app.state.sessions
    try:
        session = sessions.start(url, speakers, assistant, str(uuid4()))
    except (ValueError, RuntimeError) as e:
        page = templates.index_page(sessions.active(), sessions.history(), get_settings(), error=str(e))
        return HTMLResponse(page, status_code=400)
    return RedirectResponse(f"/t/{session.file.name}", status_code=303)


@router.post("/sessions/{sid}/stop")
async def stop(request: Request, sid: str) -> RedirectResponse:
    """Останавливает расшифровку.

    Args:
        request: запрос.
        sid: идентификатор сессии.

    Returns:
        Переход обратно на страницу расшифровки.
    """
    sessions = request.app.state.sessions
    sessions.stop(sid)
    session = sessions.sessions.get(sid)
    return RedirectResponse(f"/t/{session.file.name}" if session else "/", status_code=303)


@router.get("/t/{name}", response_class=HTMLResponse)
async def transcript(request: Request, name: str) -> HTMLResponse:
    """Страница живой расшифровки с панелью bb.

    Args:
        request: запрос.
        name: имя файла.

    Returns:
        HTML.

    Raises:
        HTTPException: 404 — нет такого файла.
    """
    sessions = request.app.state.sessions
    try:
        sessions.read(name)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail="нет такой расшифровки") from e
    return HTMLResponse(templates.transcript_page(name, sessions.by_file(name), get_settings().page_poll_ms))


@router.get("/t/{name}/data")
async def data(request: Request, name: str) -> dict:
    """Текст, состояние расшифровки и заметки bb для обновления страницы.

    Args:
        request: запрос.
        name: имя файла.

    Returns:
        {"text", "status", "active", "transcribing", "bb": {"enabled", "status", "notes"}}.

    Raises:
        HTTPException: 404 — нет такого файла.
    """
    sessions = request.app.state.sessions
    try:
        text, notes = sessions.read(name), sessions.notes(name)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail="нет такой расшифровки") from e
    session = sessions.by_file(name)
    assistant = session.assistant if session else None
    return {
        "text": text,
        "status": session.status if session else "из истории",
        "active": bool(session and session.active),
        "transcribing": bool(session and session.transcribing),
        "bb": {"enabled": assistant is not None, "status": assistant.status if assistant else None, "notes": notes},
    }


@router.post("/t/{name}/ask")
async def ask(request: Request, name: str, question: str = Form(...)) -> dict[str, bool]:
    """Вопрос по созвону: уходит в тред bb вместе с ещё не отправленными репликами; ответ появится в заметках.

    Args:
        request: запрос.
        name: имя файла расшифровки.
        question: вопрос.

    Returns:
        {"ok": true}.

    Raises:
        HTTPException: 400 — пустой вопрос, 409 — у расшифровки нет треда bb.
    """
    try:
        await request.app.state.sessions.ask(name, question, str(uuid4()))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    return {"ok": True}


@router.get("/t/{name}/raw")
async def raw(request: Request, name: str) -> PlainTextResponse:
    """Файл расшифровки для скачивания.

    Args:
        request: запрос.
        name: имя файла.

    Returns:
        Markdown вложением.

    Raises:
        HTTPException: 404 — нет такого файла.
    """
    try:
        text = request.app.state.sessions.read(name)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail="нет такой расшифровки") from e
    return PlainTextResponse(text, media_type="text/markdown; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/t/{name}/bb")
async def bb_notes(request: Request, name: str) -> PlainTextResponse:
    """Заметки bb по созвону (ответы, вопросы, итоги) для скачивания.

    Args:
        request: запрос.
        name: имя файла расшифровки.

    Returns:
        Markdown вложением.

    Raises:
        HTTPException: 404 — нет такого файла.
    """
    try:
        notes = request.app.state.sessions.notes(name)
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail="нет такой расшифровки") from e
    text = templates.notes_markdown(name, notes)
    filename = name.removesuffix(".md") + ".bb.md"
    return PlainTextResponse(text, media_type="text/markdown; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{filename}"'})
