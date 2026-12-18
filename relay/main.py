"""relay: принимает звук по WebSocket (/asr) и пересылает его в Yandex SpeechKit API v3."""

import logging
import os
import signal
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from routers.asr import router
from service.speechkit import SpeechKitService
from settings import get_settings

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Поднимает SpeechKitService и проверяет связь; если не вышло — останавливает процесс через SIGTERM.

    Args:
        app: приложение; сервис кладётся в app.state.speechkit.

    Yields:
        Управление FastAPI на время работы.
    """
    settings = get_settings()
    app.state.speechkit = SpeechKitService(settings)
    try:
        await app.state.speechkit.start()
        logger.info(f"SpeechKit {settings.endpoint} доступен")
    except RuntimeError as e:
        logger.error(f"Шлюз не стартовал: {e}")
        os.kill(os.getpid(), signal.SIGTERM)
    yield
    await app.state.speechkit.close()


app = FastAPI(title="relay", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(router)
