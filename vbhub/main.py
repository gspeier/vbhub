import uvicorn

from .api import create_app
from .config import Settings
from .redact import install_logging


def run() -> None:
    install_logging()
    settings = Settings.from_env()
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port, log_level="info", log_config=None)


if __name__ == "__main__":
    run()
