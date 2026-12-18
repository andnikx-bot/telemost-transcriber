"""Сессии расшифровки трансляций Телемоста: запуск, остановка, список, чтение файлов."""

import asyncio
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import live
from settings import Settings

logger = logging.getLogger(__name__)
LIVE_URL = re.compile(r"^https://telemost\.yandex\.ru/live/([0-9a-f]{32})/?$")
FILE_NAME = re.compile(r"^telemost_[\w-]+\.md$")


@dataclass
class Session:
    """Одна расшифровка трансляции.

    Attributes:
        id: короткий идентификатор.
        live_url: ссылка для зрителей.
        file: файл расшифровки.
        speakers: определять ли говорящих.
        started: время запуска (unix).
        status: что сейчас происходит, для интерфейса.
        task: фоновая задача.
    """

    id: str
    live_url: str
    file: Path
    speakers: bool
    started: float = field(default_factory=time.time)
    status: str = "запускается"
    task: asyncio.Task | None = None

    @property
    def active(self) -> bool:
        """Идёт ли расшифровка.

        Returns:
            True, пока фоновая задача не завершилась.
        """
        return self.task is not None and not self.task.done()


class SessionService:
    """Запускает расшифровки трансляций фоновыми задачами и отдаёт их файлы.

    Example:
        >>> service = SessionService(get_settings())
        >>> session = service.start("https://telemost.yandex.ru/live/c696…", speakers=True, trace="5f0c…")
        >>> service.read(session.file.name)
        '# Трансляция Телемоста …'
    """

    def __init__(self, settings: Settings, ffmpeg: str = "ffmpeg") -> None:
        """Сохраняет настройки.

        Args:
            settings: настройки (папка расшифровок, шлюз, лимит одновременных расшифровок…).
            ffmpeg: путь к ffmpeg.
        """
        self.settings, self.ffmpeg = settings, ffmpeg
        self.sessions: dict[str, Session] = {}

    def start(self, live_url: str, speakers: bool, trace: str) -> Session:
        """Запускает расшифровку; если эта трансляция уже расшифровывается — возвращает идущую сессию.

        Args:
            live_url: ссылка для зрителей https://telemost.yandex.ru/live/<32 символа>.
            speakers: определять говорящих.
            trace: идентификатор запроса для логов.

        Returns:
            Session.

        Raises:
            ValueError: ссылка не на трансляцию Телемоста.
            RuntimeError: уже идёт MAX_SESSIONS расшифровок.
        """
        found = LIVE_URL.match(live_url.strip().split("?")[0].split("#")[0])
        if not found:
            raise ValueError("Нужна ссылка для зрителей вида https://telemost.yandex.ru/live/…")
        url = f"https://telemost.yandex.ru/live/{found.group(1)}"
        running = [s for s in self.sessions.values() if s.active]
        if same := next((s for s in running if s.live_url == url), None):
            return same
        if len(running) >= self.settings.max_sessions:
            raise RuntimeError(f"Уже идут {len(running)} расшифровки — остановите одну из них")
        sid = uuid.uuid4().hex[:6]
        session = Session(sid, url, self.settings.out_dir / f"telemost_{time.strftime('%Y-%m-%d_%H-%M')}_{sid}.md", speakers)
        session.task = asyncio.create_task(self._run(session, trace))
        self.sessions[sid] = session
        logger.info(f"Trace: {trace} | сессия {sid}: {url}, говорящие {'да' if speakers else 'нет'}")
        return session

    def stop(self, sid: str) -> None:
        """Останавливает расшифровку.

        Args:
            sid: идентификатор сессии.
        """
        if (session := self.sessions.get(sid)) and session.active:
            session.task.cancel()

    def by_file(self, name: str) -> Session | None:
        """Сессия, которая пишет в этот файл.

        Args:
            name: имя файла.

        Returns:
            Session или None (файл из истории).
        """
        return next((s for s in self.sessions.values() if s.file.name == name), None)

    def active(self) -> list[Session]:
        """Сессии этого запуска сервиса, новые первыми.

        Returns:
            Список сессий.
        """
        return sorted(self.sessions.values(), key=lambda s: s.started, reverse=True)

    def history(self, limit: int = 30) -> list[Path]:
        """Файлы расшифровок, новые первыми.

        Args:
            limit: сколько файлов вернуть.

        Returns:
            Пути к .md.
        """
        files = [p for p in self.settings.out_dir.glob("telemost_*.md") if FILE_NAME.match(p.name)]
        return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)[:limit]

    def read(self, name: str) -> str:
        """Текст расшифровки.

        Args:
            name: имя файла в папке расшифровок.

        Returns:
            Содержимое файла.

        Raises:
            FileNotFoundError: имя недопустимо или файла нет.
        """
        path = self.settings.out_dir / name
        if not FILE_NAME.match(name) or not path.is_file():
            raise FileNotFoundError(name)
        return path.read_text(encoding="utf-8")

    async def close(self) -> None:
        """Останавливает все расшифровки при остановке сервиса."""
        tasks = [s.task for s in self.sessions.values() if s.active]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _run(self, session: Session, trace: str) -> None:
        """Фоновая задача: live.watch с обновлением статуса сессии.

        Args:
            session: сессия.
            trace: идентификатор запроса для логов.
        """

        def on_status(text: str) -> None:
            session.status = text
            logger.info(f"Trace: {trace} | сессия {session.id}: {text}")

        try:
            await live.watch(session.live_url, session.file, self.settings, session.speakers, on_status, self.ffmpeg)
        except asyncio.CancelledError:
            on_status("остановлена")
            raise
        except Exception as e:  # сеть, шлюз, ffmpeg: показываем в интерфейсе, сервис живёт дальше
            on_status(f"ошибка: {e}")
            logger.exception(f"Trace: {trace} | сессия {session.id} упала")
