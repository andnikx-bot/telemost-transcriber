"""Роуты шлюза: только связывают клиента с SpeechKitService."""

import logging
from contextlib import suppress
from uuid import uuid4

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

router = APIRouter()
logger = logging.getLogger(__name__)


@router.get("/health")
async def health() -> dict[str, str]:
    """Проверка живости шлюза.

    Returns:
        {"status": "ok"}.
    """
    return {"status": "ok"}


@router.websocket("/asr")
async def asr(websocket: WebSocket, language: str | None = None) -> None:
    """Принимает звук клиента и отдаёт события распознавания.

    Клиент шлёт бинарные кадры PCM s16le моно (частота — SPEECHKIT_SAMPLE_RATE), текстовый кадр — конец звука.
    Шлюз отвечает JSON: partial, final, done или error.

    Args:
        websocket: соединение с клиентом.
        language: код языка ("ru-RU", "auto"); по умолчанию SPEECHKIT_LANGUAGE.
    """
    trace = str(uuid4())
    await websocket.accept()
    logger.info(f"Trace: {trace} | клиент подключился, язык {language or 'по умолчанию'}")

    async def receive() -> bytes | None:
        message = await websocket.receive()
        return (message.get("bytes") or None) if message["type"] == "websocket.receive" else None

    try:
        await websocket.app.state.speechkit.transcribe(receive, websocket.send_json, trace, language)
        logger.info(f"Trace: {trace} | сессия завершена")
    except WebSocketDisconnect:
        logger.info(f"Trace: {trace} | клиент отключился")
    except RuntimeError as e:
        logger.error(f"Trace: {trace} | {e}")
        with suppress(Exception):
            await websocket.send_json({"type": "error", "message": str(e)})
    finally:
        with suppress(Exception):
            await websocket.close()
