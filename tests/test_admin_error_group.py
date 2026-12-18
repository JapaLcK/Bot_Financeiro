import asyncio

from starlette.requests import Request

import core.admin_dashboard as admin


class UniqueViolation(Exception):
    sqlstate = "23505"


def _request():
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/boom",
            "root_path": "",
            "query_string": b"",
            "headers": [],
            "scheme": "http",
            "server": ("testserver", 80),
            "client": ("testclient", 123),
        }
    )
    request.state.session_user_id = None
    return request


def test_admin_error_logging_middleware_unwraps_single_exception_group(monkeypatch):
    logged = []

    async def _spy(*args, **kwargs):
        logged.append((args, kwargs))

    monkeypatch.setattr(admin, "log_system_event", _spy)

    inner = UniqueViolation("duplicate key")
    try:
        raise inner
    except UniqueViolation:
        pass
    assert inner.__context__ is None

    async def _call_next(request):
        raise ExceptionGroup("task group", [inner])

    response = asyncio.run(admin.admin_error_logging_middleware(_request(), _call_next))

    assert response.status_code == 500
    assert len(logged) == 1
    args, kwargs = logged[0]
    assert args[1] == "http_unhandled_exception"
    assert args[2] == "UniqueViolation"
    assert kwargs["details"]["exc_type"] == "UniqueViolation"
    assert kwargs["details"]["sqlstate"] == "23505"
