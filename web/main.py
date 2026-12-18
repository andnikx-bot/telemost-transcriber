"""web: веб-форма живой расшифровки трансляций Телемоста (ссылка → файл в реальном времени) с подсказками bb."""

import asyncio
import logging
import os
import signal
import urllib.request
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI

from routers.web import public, router
from service.assistant import BbClient, BbError
from service.sessions import SessionService
from settings import get_settings

settings = get_settings()
logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)  # без строки на каждый опрос bb
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Создаёт SessionService и проверяет связи.

    Пароль формы и шлюз распознавания обязательны: без них SIGTERM. bb необязателен: если он недоступен,
    форма работает, а подсказки заработают, когда bb поднимется (тред создаётся при каждом запуске заново).

    Args:
        app: приложение; сервис кладётся в app.state.sessions.

    Yields:
        Управление FastAPI на время работы.
    """
    bb = BbClient(settings) if settings.bb_enabled else None
    app.state.sessions = SessionService(settings, bb)
    try:
        if not settings.web_password:
            raise RuntimeError("не задан WEB_PASSWORD")
        await asyncio.to_thread(lambda: urllib.request.urlopen(settings.relay_health, timeout=10).read())
        logger.info(f"шлюз {settings.relay_health} доступен")
    except (OSError, RuntimeError) as e:
        logger.error(f"форма не стартовала: {e}")
        os.kill(os.getpid(), signal.SIGTERM)
    if bb:
        try:
            await bb.check()
            logger.info(f"bb {settings.bb_url} доступен, подсказки раз в {settings.bb_interval_min:g} мин")
        except (httpx.HTTPError, BbError) as e:
            logger.warning(f"bb недоступен, расшифровка работает без подсказок, пока он не поднимется: {e}")
    else:
        logger.info("подсказки bb выключены: не заданы BB_URL и BB_ACCESS_TOKEN")
    yield
    await app.state.sessions.close()
    if bb:
        await bb.close()


app = FastAPI(title="telemost-transcriber", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(public)
app.include_router(router)
