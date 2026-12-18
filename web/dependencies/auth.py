"""Вход в веб-форму по логину и паролю (HTTP Basic): WEB_USER и WEB_PASSWORD из .env."""

import secrets

from fastapi import Depends, HTTPException
from fastapi.security import HTTPBasic, HTTPBasicCredentials

from settings import get_settings

basic = HTTPBasic(realm="telemost")


def require_login(given: HTTPBasicCredentials = Depends(basic)) -> None:
    """Пускает запрос с верными логином и паролем.

    Args:
        given: логин и пароль из заголовка Authorization.

    Raises:
        HTTPException: 401 — неверный логин или пароль (браузер покажет окно входа).

    Example:
        >>> require_login(HTTPBasicCredentials(username="telemost", password="…"))
    """
    settings = get_settings()
    user_ok = secrets.compare_digest(given.username.encode(), settings.web_user.encode())
    password_ok = secrets.compare_digest(given.password.encode(), settings.web_password.encode())
    if not (user_ok and password_ok and settings.web_password):
        raise HTTPException(status_code=401, detail="неверный логин или пароль", headers={"WWW-Authenticate": 'Basic realm="telemost"'})
