"""Сессии расшифровки трансляций Телемоста: запуск, остановка, список, чтение файлов, вопросы к bb."""

import asyncio
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import live
from service.assistant import BbClient, CallAssistant, read_notes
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
        status: что сейчас происходит с расшифровкой, для интерфейса.
        task: фоновая задача расшифровки.
        assistant: тред bb этого созвона или None (подсказки выключены).
        assistant_task: фоновая задача подсказок bb.
    """

    id: str
    live_url: str
    file: Path
    speakers: bool
    started: float = field(default_factory=time.time)
    status: str = "запускается"
    task: asyncio.Task | None = None
    assistant: CallAssistant | None = None
    assistant_task: asyncio.Task | None = None

    @property
    def transcribing(self) -> bool:
        """Идёт ли расшифровка.

        Returns:
            True, пока задача расшифровки не завершилась.
        """
        return self.task is not None and not self.task.done()

    @property
    def active(self) -> bool:
        """Есть ли ещё работа: расшифровка, подсказки bb (в том числе итоги) или ответ на вопрос.

        Returns:
            True, пока страница должна обновляться.
        """
        assistant_busy = self.assistant is not None and (
            bool(self.assistant.tasks) or (self.assistant_task is not None and not self.assistant_task.done())
        )
        return self.transcribing or assistant_busy


class SessionService:
    """Запускает расшифровки трансляций фоновыми задачами, отдаёт их файлы и передаёт вопросы в bb.

    Example:
        >>> service = SessionService(get_settings(), BbClient(get_settings()))
        >>> session = service.start("https://telemost.yandex.ru/live/c696…", speakers=True, assistant=True, trace="5f0c…")
        >>> await service.ask(session.file.name, "Что решили по релизу?")
        >>> service.read(session.file.name)
        '# Трансляция Телемоста …'
    """

    def __init__(self, settings: Settings, bb: BbClient | None = None, ffmpeg: str = "ffmpeg") -> None:
        """Сохраняет настройки.

        Args:
            settings: настройки (папка расшифровок, шлюз, лимит одновременных расшифровок…).
            bb: клиент API bb или None, если подсказки bb выключены.
            ffmpeg: путь к ffmpeg.
        """
        self.settings, self.bb, self.ffmpeg = settings, bb, ffmpeg
        self.sessions: dict[str, Session] = {}

    def start(self, live_url: str, speakers: bool, assistant: bool, trace: str) -> Session:
        """Запускает расшифровку; если эта трансляция уже расшифровывается — возвращает идущую сессию.

        Args:
            live_url: ссылка для зрителей https://telemost.yandex.ru/live/<32 символа>.
            speakers: определять говорящих.
            assistant: подсказки bb (если bb включён в .env).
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
        running = [s for s in self.sessions.values() if s.transcribing]
        if same := next((s for s in running if s.live_url == url), None):
            return same
        if len(running) >= self.settings.max_sessions:
            raise RuntimeError(f"Уже идут {len(running)} расшифровки — остановите одну из них")
        sid = uuid.uuid4().hex[:6]
        session = Session(sid, url, self.settings.out_dir / f"telemost_{time.strftime('%Y-%m-%d_%H-%M')}_{sid}.md", speakers)
        if assistant and self.bb:
            helper = CallAssistant(self.bb, self.settings, session.file, f"Созвон {time.strftime('%d.%m %H:%M')}", url)
            session.assistant, session.assistant_task = helper, asyncio.create_task(helper.run())
        session.task = asyncio.create_task(self._run(session, trace))
        self.sessions[sid] = session
        logger.info(f"Trace: {trace} | сессия {sid}: {url}, говорящие {'да' if speakers else 'нет'}, bb {'да' if session.assistant else 'нет'}")
        return session

    def stop(self, sid: str) -> None:
        """Останавливает расшифровку; bb после этого получит остаток реплик и подведёт итоги.

        Args:
            sid: идентификатор сессии.
        """
        if (session := self.sessions.get(sid)) and session.task and not session.task.done():
            session.task.cancel()

    async def ask(self, name: str, question: str, trace: str) -> None:
        """Передаёт вопрос по созвону в его тред bb (вместе с ещё не отправленными репликами).

        Args:
            name: имя файла расшифровки.
            question: вопрос.
            trace: идентификатор запроса для логов.

        Raises:
            ValueError: пустой вопрос.
            RuntimeError: у этой расшифровки нет подсказок bb в текущем запуске сервиса.
        """
        question = question.strip()
        if not question:
            raise ValueError("Пустой вопрос")
        session = self.by_file(name)
        if session is None or session.assistant is None:
            raise RuntimeError("У этой расшифровки нет треда bb: подсказки работают только для расшифровок, запущенных с галочкой bb")
        logger.info(f"Trace: {trace} | сессия {session.id}: вопрос к bb, {len(question)} символов")
        await session.assistant.ask(question)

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
        return self._path(name).read_text(encoding="utf-8")

    def notes(self, name: str) -> list[dict]:
        """Заметки bb по расшифровке: ответы, вопросы, ошибки.

        Args:
            name: имя файла расшифровки.

        Returns:
            Список {"at", "who", "text"}.

        Raises:
            FileNotFoundError: имя недопустимо или расшифровки нет.
        """
        return read_notes(self._path(name))

    async def close(self) -> None:
        """Останавливает расшифровки и подсказки при остановке сервиса (итоги в этом случае не запрашиваются)."""
        tasks = []
        for s in self.sessions.values():
            tasks += [s.task, s.assistant_task, *(s.assistant.tasks if s.assistant else ())]
        tasks = [t for t in tasks if t is not None and not t.done()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def _path(self, name: str) -> Path:
        """Путь к расшифровке с проверкой имени.

        Args:
            name: имя файла.

        Returns:
            Путь в папке расшифровок.

        Raises:
            FileNotFoundError: имя недопустимо или файла нет.
        """
        path = self.settings.out_dir / name
        if not FILE_NAME.match(name) or not path.is_file():
            raise FileNotFoundError(name)
        return path

    async def _run(self, session: Session, trace: str) -> None:
        """Фоновая задача: live.watch с обновлением статуса; в конце — сигнал треду bb подвести итоги.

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
        finally:
            if session.assistant:
                session.assistant.end()
