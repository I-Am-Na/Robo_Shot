"""CLI 서버 로그에 시각(YYYY-MM-DD HH:MM:SS)을 함께 출력하도록 로깅 포맷을 설정한다."""

from datetime import datetime
import logging
from zoneinfo import ZoneInfo

from uvicorn.logging import AccessFormatter, DefaultFormatter

DATE_FMT = "%Y-%m-%d %H:%M:%S"
DEFAULT_FMT = "%(asctime)s %(levelprefix)s %(message)s"
APP_FMT = "%(asctime)s %(levelprefix)s [%(name)s] %(message)s"
ACCESS_FMT = '%(asctime)s %(levelprefix)s %(client_addr)s - "%(request_line)s" %(status_code)s'

_HANDLER_ATTR = "_robo_shot_logging_handler"


def _make_converter(timezone_name: str):
    tz = ZoneInfo(timezone_name)

    def _converter(timestamp: float):
        return datetime.fromtimestamp(timestamp, tz).timetuple()

    return _converter


def _apply_formatter(logger: logging.Logger, formatter_cls: type[logging.Formatter], fmt: str, converter) -> None:
    for handler in logger.handlers:
        use_colors = getattr(handler.formatter, "use_colors", None)
        formatter = formatter_cls(fmt=fmt, datefmt=DATE_FMT, use_colors=use_colors)
        formatter.converter = converter
        handler.setFormatter(formatter)


def configure_logging(timezone_name: str = "Asia/Seoul") -> None:
    """uvicorn(default/error/access) 및 앱(src.*) 로그에 시각이 함께 찍히도록 설정한다."""
    converter = _make_converter(timezone_name)

    for name in ("uvicorn", "uvicorn.error"):
        _apply_formatter(logging.getLogger(name), DefaultFormatter, DEFAULT_FMT, converter)
    _apply_formatter(logging.getLogger("uvicorn.access"), AccessFormatter, ACCESS_FMT, converter)

    app_logger = logging.getLogger("src")
    app_logger.setLevel(logging.INFO)
    app_logger.propagate = False

    if not any(getattr(h, _HANDLER_ATTR, False) for h in app_logger.handlers):
        handler = logging.StreamHandler()
        setattr(handler, _HANDLER_ATTR, True)
        app_logger.addHandler(handler)
    _apply_formatter(app_logger, DefaultFormatter, APP_FMT, converter)
