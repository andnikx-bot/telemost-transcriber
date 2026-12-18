"""Настройки шлюза из окружения. Все значения задаются в .env в корне репозитория (шаблон — .env.example)."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Параметры Yandex SpeechKit API v3: переменные окружения SPEECHKIT_*.

    Attributes:
        api_key: API-ключ сервисного аккаунта Yandex Cloud с ролью ai.speechkit-stt.user.
        endpoint: адрес gRPC API.
        model: модель распознавания, "general" — основная.
        language: язык ("ru-RU"), "auto" — определять автоматически.
        sample_rate: частота PCM s16le моно от клиента, Гц.
        text_normalization: регистр и числа цифрами в итоговом тексте.
        literature_text: знаки препинания в итоговом тексте.
        profanity_filter: маскировать нецензурную лексику.
        data_logging: разрешить Яндексу сохранять звук и текст.
        connect_timeout_s: сколько ждать gRPC-канал при старте.
        max_retries: сколько раз подряд переоткрывать поток, если SpeechKit закрыл его без ответа.

    Example:
        >>> get_settings().language
        'ru-RU'
    """

    model_config = SettingsConfigDict(env_prefix="SPEECHKIT_")

    api_key: str = ""
    endpoint: str = "stt.api.cloud.yandex.net:443"
    model: str = "general"
    language: str = "ru-RU"
    sample_rate: int = 16000
    text_normalization: bool = True
    literature_text: bool = True
    profanity_filter: bool = False
    data_logging: bool = False
    connect_timeout_s: float = 10.0
    max_retries: int = 5


@lru_cache
def get_settings() -> Settings:
    """Читает настройки один раз на процесс.

    Returns:
        Settings из окружения.
    """
    return Settings()
