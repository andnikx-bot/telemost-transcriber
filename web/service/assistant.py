"""Подсказки bb на созвоне: на каждую расшифровку — тред агента bb harness.

Раз в BB_INTERVAL_MIN минут в тред уходят только новые реплики расшифровки (инкремент). Вопрос уходит
вместе с репликами, которые ещё не отправлялись, поэтому модель отвечает с учётом всего, что уже сказано.
Ответы bb, вопросы и ошибки пишутся рядом с расшифровкой в <имя>.bb.jsonl.
"""

import asyncio
import json
import logging
import time
from pathlib import Path

import httpx

from settings import Settings

logger = logging.getLogger(__name__)

PROVIDER = "bb-harness"
PROJECT = "proj_personal"  # встроенный проект bb для тредов без проекта («Agent chooses» в интерфейсе bb)
PROMPT = Path(__file__).resolve().parent.parent / "prompts" / "call_assistant.md"
BUSY = {"pending", "starting", "active", "stopping"}
SILENT = {"", "—", "–", "-"}  # так агент отвечает, когда сказать нечего
POLL_S = 2.0
FINAL_ASK = "Созвон закончился. Подведи итоги: о чём договорились, задачи с ответственными и сроками, открытые вопросы."


def hhmm(ts: float) -> str:
    """Время по часам сервера.

    Args:
        ts: unix-время.

    Returns:
        Строка «ЧЧ:ММ».
    """
    return time.strftime("%H:%M", time.localtime(ts))


def notes_path(transcript: Path) -> Path:
    """Файл заметок bb рядом с расшифровкой.

    Args:
        transcript: файл расшифровки telemost_….md.

    Returns:
        Путь telemost_….bb.jsonl.

    Example:
        >>> notes_path(Path("/out/telemost_2026-12-18_22-00_ab12cd.md")).name
        'telemost_2026-12-18_22-00_ab12cd.bb.jsonl'
    """
    return transcript.with_suffix(".bb.jsonl")


def read_notes(transcript: Path) -> list[dict]:
    """Заметки bb по расшифровке.

    Args:
        transcript: файл расшифровки.

    Returns:
        Список {"at": unix-время, "who": "bb" | "you" | "system", "text": ...}; пусто, если заметок нет.
    """
    path = notes_path(transcript)
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


class BbError(RuntimeError):
    """bb отказал: ошибка API, хода агента или таймаут ответа."""


class BbClient:
    """Клиент API bb (/api/v1) с локальным токеном bb (Authorization: Bearer bbl_<BB_ACCESS_TOKEN>).

    Example:
        >>> client = BbClient(get_settings())
        >>> thread_id = await client.create_thread("Созвон 18.12 22:00", "Ответь одним словом: Готов")
        >>> await client.wait_reply(thread_id)
        'Готов'
    """

    def __init__(self, settings: Settings) -> None:
        """Готовит HTTP-клиент; соединение проверяет check().

        Args:
            settings: адрес bb, токен, модель, таймаут ответа.
        """
        self.settings = settings
        self.http = httpx.AsyncClient(
            base_url=f"{settings.bb_url.rstrip('/')}/api/v1",
            headers={"Authorization": f"Bearer bbl_{settings.bb_access_token}"},
            timeout=30,
        )

    async def close(self) -> None:
        """Закрывает HTTP-клиент."""
        await self.http.aclose()

    async def check(self) -> None:
        """Проверяет, что bb отвечает и принимает токен.

        Raises:
            BbError: bb ответил ошибкой (например, 401 — не тот BB_ACCESS_TOKEN).
            httpx.HTTPError: bb недоступен.
        """
        await self._request("GET", "/system/config")

    async def model(self) -> str:
        """Модель для нового треда: BB_MODEL или модель по умолчанию у аккаунта, в который вошли в bb harness.

        Returns:
            Идентификатор модели bb harness.

        Raises:
            BbError: в bb harness не выполнен вход ни в одну модель.
        """
        options = await self._request("GET", "/system/execution-options", params={"providerId": PROVIDER})
        models = options.get("models") or []
        wanted = self.settings.bb_model.strip().lower()
        if wanted:
            exact = next((m for m in models if wanted in (m["model"].lower(), m["id"].lower(), m["displayName"].lower())), None)
            similar = next((m for m in models if wanted in m["model"].lower()), None)  # «claude-sonnet-5-5» → «anthropic/claude-sonnet-5-5»
            found = exact or similar
            return found["model"] if found else self.settings.bb_model.strip()
        if not models:
            raise BbError("в bb harness нет моделей: войдите в модель (bb-sign-in или Settings → Plugins → bb harness)")
        return next((m for m in models if m.get("isDefault")), models[0])["model"]

    async def create_thread(self, title: str, text: str) -> str:
        """Создаёт тред bb harness с первым сообщением.

        Args:
            title: заголовок треда в bb.
            text: первое сообщение.

        Returns:
            id треда.
        """
        body = {
            "projectId": PROJECT,
            "providerId": PROVIDER,
            "model": await self.model(),
            "origin": "sdk",
            "title": title,
            "environment": {"type": "project-default"},
            "input": [{"type": "text", "text": text, "mentions": []}],
        }
        return (await self._request("POST", "/threads", json=body))["id"]

    async def send(self, thread_id: str, text: str) -> None:
        """Отправляет сообщение в тред; если агент ещё отвечает, сообщение встаёт в очередь треда.

        Args:
            thread_id: id треда.
            text: сообщение.
        """
        body = {"input": [{"type": "text", "text": text, "mentions": []}], "mode": "queue-if-active"}
        await self._request("POST", f"/threads/{thread_id}/send", json=body)

    async def wait_reply(self, thread_id: str) -> str:
        """Ждёт, пока агент закончит ход, и возвращает его ответ.

        Args:
            thread_id: id треда, куда только что отправлено сообщение.

        Returns:
            Текст ответа агента (может быть пустым).

        Raises:
            BbError: ход закончился ошибкой или не закончился за BB_TURN_TIMEOUT_S.
        """
        started = time.monotonic()
        seen_busy = False
        while time.monotonic() - started < self.settings.bb_turn_timeout_s:
            await asyncio.sleep(POLL_S)
            status = (await self._request("GET", f"/threads/{thread_id}"))["status"]
            if status in BUSY:
                seen_busy = True
            elif status == "error":
                raise BbError("ход агента завершился ошибкой, подробности — в треде bb")
            elif seen_busy or time.monotonic() - started > 3 * POLL_S:  # короткий ход мог пройти между опросами
                return ((await self._request("GET", f"/threads/{thread_id}/output")).get("output") or "").strip()
        raise BbError(f"bb не ответил за {self.settings.bb_turn_timeout_s:.0f} с")

    async def _request(self, method: str, path: str, **kwargs: object) -> dict:
        """Запрос к API bb.

        Args:
            method: HTTP-метод.
            path: путь после /api/v1.
            **kwargs: json, params для httpx.

        Returns:
            Ответ bb (JSON).

        Raises:
            BbError: bb ответил кодом ошибки.
        """
        response = await self.http.request(method, path, **kwargs)
        if response.is_error:
            try:
                detail = response.json().get("message") or response.text
            except ValueError:
                detail = response.text
            raise BbError(f"bb {method} {path}: HTTP {response.status_code} {detail[:300]}")
        return response.json()


class CallAssistant:
    """Тред bb на один созвон: создаёт его, шлёт инкременты расшифровки по расписанию, вопросы и итоги в конце.

    Отметка offset — сколько байт расшифровки уже ушло в bb. Автоотправка и вопрос сдвигают её до конца файла
    в момент отправки, поэтому каждая реплика попадает в bb ровно один раз. Пример при BB_INTERVAL_MIN=5:
    авто в 22:31, вопрос в 22:34 (с репликами 22:31–22:34), авто в 22:36 (только 22:34–22:36).

    Example:
        >>> assistant = CallAssistant(client, settings, Path("/out/telemost_….md"), "Созвон 18.12 22:00", url)
        >>> task = asyncio.create_task(assistant.run())
        >>> await assistant.ask("Что мы решили по релизу?")
        >>> assistant.end()  # трансляция закончилась: последний кусок и итоги
    """

    def __init__(self, client: BbClient, settings: Settings, transcript: Path, title: str, live_url: str) -> None:
        """Готовит состояние; тред создаёт run().

        Args:
            client: клиент API bb.
            settings: настройки (BB_INTERVAL_MIN и др.).
            transcript: файл расшифровки, который дописывает live.watch.
            title: заголовок треда в bb.
            live_url: ссылка на трансляцию (для первого сообщения).
        """
        self.client, self.settings, self.transcript = client, settings, transcript
        self.title, self.live_url = title, live_url
        self.thread_id: str | None = None
        self.offset = 0
        self.since = time.time()
        self.next_at = time.time() + settings.bb_interval_min * 60
        self.status = "создаёт тред"
        self.lock = asyncio.Lock()
        self.ended = asyncio.Event()
        self.tasks: set[asyncio.Task] = set()

    async def run(self) -> None:
        """Основной цикл: тред, затем инкременты раз в BB_INTERVAL_MIN минут; после end() — последний кусок и итоги."""
        await self._ensure_thread()
        interval = self.settings.bb_interval_min * 60
        while not self.ended.is_set():
            try:
                await asyncio.wait_for(self.ended.wait(), timeout=max(0.0, self.next_at - time.time()))
            except TimeoutError:
                while self.next_at <= time.time():  # расписание не сдвигается из-за долгих ответов
                    self.next_at += interval
                await self._turn()
        await self._turn(final=True)
        self.status = "созвон закончился"

    async def ask(self, question: str) -> None:
        """Ставит вопрос в работу и сразу возвращается: ответ появится в заметках.

        Перед вопросом в bb уходят реплики, которые ещё не отправлялись.

        Args:
            question: вопрос пользователя.
        """
        self._note("you", question)
        task = asyncio.create_task(self._turn(question=question))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    def end(self) -> None:
        """Сообщает, что расшифровка закончилась: run() отправит остаток и попросит итоги."""
        self.ended.set()

    async def _ensure_thread(self) -> bool:
        """Создаёт тред при первом вызове или после неудачи.

        Returns:
            True, если тред есть.
        """
        if self.thread_id:
            return True
        async with self.lock:
            if self.thread_id:
                return True
            try:
                self.thread_id = await self.client.create_thread(self.title, self._intro())
            except (httpx.HTTPError, BbError) as e:
                self._fail(f"тред bb не создан: {e}")
                return False
            logger.info(f"bb: тред {self.thread_id} для {self.transcript.name}")
            self.status = "тред создан, ждёт ответа"
            try:
                await self.client.wait_reply(self.thread_id)
                self.status = f"на связи, следующий кусок в {hhmm(self.next_at)}"
            except (httpx.HTTPError, BbError) as e:
                self._fail(f"bb не ответил на первое сообщение: {e}")
            return True

    async def _turn(self, question: str | None = None, final: bool = False) -> None:
        """Отправляет в тред новые реплики (и вопрос или просьбу об итогах) и записывает ответ.

        Тишину без вопроса не отправляет. Отметка сдвигается только после успешной отправки:
        при сбое те же реплики уйдут в следующий раз.

        Args:
            question: вопрос пользователя или None.
            final: последний кусок созвона и просьба подвести итоги.
        """
        if not await self._ensure_thread() or self.thread_id is None:
            return
        thread_id = self.thread_id
        async with self.lock:
            lines, offset = self._increment()
            if not lines and question is None and not final:
                self.status = f"тишина, следующий кусок в {hhmm(self.next_at)}"
                return
            now = time.time()
            text = f"Расшифровка {hhmm(self.since)}–{hhmm(now)}:\n" + ("\n".join(lines) or "(новых реплик нет)")
            if question:
                text += f"\n\nВопрос: {question}"
            if final:
                text += f"\n\n{FINAL_ASK}"
            self.status = "думает…"
            try:
                await self.client.send(thread_id, text)
                self.offset, self.since = offset, now
                reply = await self.client.wait_reply(thread_id)
            except (httpx.HTTPError, BbError) as e:
                self._fail(f"ошибка bb: {e}")
                return
            if reply not in SILENT:
                self._note("bb", reply)
            self.status = "итоги готовы" if final else f"на связи, следующий кусок в {hhmm(self.next_at)}"

    def _increment(self) -> tuple[list[str], int]:
        """Реплики, дописанные в расшифровку после отметки; незаконченная последняя строка остаётся на потом.

        Returns:
            (реплики вида «[22:31:05] Иван Петров: текст», новая отметка в байтах).
        """
        try:
            with self.transcript.open("rb") as f:
                f.seek(self.offset)
                data = f.read()
        except FileNotFoundError:
            return [], self.offset
        end = data.rfind(b"\n") + 1
        text = data[:end].decode("utf-8", errors="replace")
        lines = [line.replace("**", "") for line in text.splitlines() if line.startswith("**[")]
        return lines, self.offset + end

    def _intro(self) -> str:
        """Первое сообщение треда: роль агента и данные созвона (шаблон prompts/call_assistant.md).

        Returns:
            Текст сообщения.
        """
        interval = f"{self.settings.bb_interval_min:g}"
        return PROMPT.read_text(encoding="utf-8").format(
            interval=interval, title=self.title, url=self.live_url, started=hhmm(self.since)
        )

    def _fail(self, message: str) -> None:
        """Записывает ошибку в заметки, лог и статус.

        Args:
            message: текст ошибки.
        """
        logger.warning(f"{self.transcript.name}: {message}")
        self._note("system", message)
        self.status = "ошибка, повторю со следующим куском"

    def _note(self, who: str, text: str) -> None:
        """Дописывает заметку в <расшифровка>.bb.jsonl.

        Args:
            who: "bb", "you" или "system".
            text: текст заметки.
        """
        with notes_path(self.transcript).open("a", encoding="utf-8") as f:
            f.write(json.dumps({"at": time.time(), "who": who, "text": text}, ensure_ascii=False) + "\n")
