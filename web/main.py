"""web: веб-форма живой расшифровки трансляций Телемоста (ссылка → файл в реальном времени)."""

import asyncio
import logging
import os
import signal
import urllib.request
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from routers.web import public, router
from service.sessions import SessionService
from settings import get_settings

settings = get_settings()
logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Создаёт SessionService, проверяет пароль формы и шлюз распознавания; если чего-то нет — SIGTERM.

    Args:
        app: приложение; сервис кладётся в app.state.sessions.

    Yields:
        Управление FastAPI на время работы.
    """
    app.state.sessions = SessionService(settings)
    try:
        if not settings.web_password:
            raise RuntimeError("не задан WEB_PASSWORD")
        await asyncio.to_thread(lambda: urllib.request.urlopen(settings.relay_health, timeout=10).read())
        logger.info(f"шлюз {settings.relay_health} доступен")
    except (OSError, RuntimeError) as e:
        logger.error(f"форма не стартовала: {e}")
        os.kill(os.getpid(), signal.SIGTERM)
    yield
    await app.state.sessions.close()


app = FastAPI(title="telemost-transcriber", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(public)
app.include_router(router)
