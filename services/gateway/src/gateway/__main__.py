"""Entry point: ``python -m gateway`` starts the web server."""

from typing import Final

import uvicorn
from infestigator_common import configure_logging

from gateway.app import create_app
from gateway.settings import GatewaySettings

HOST: Final = "0.0.0.0"  # listen on all interfaces, as a container must
PORT: Final = 8000
GRACEFUL_SHUTDOWN_SECONDS: Final = 20


def main() -> None:
    """Configure logging, build the app and serve it until the process is told to stop.

    When Docker stops the container it sends SIGTERM. uvicorn then stops accepting new
    connections and waits up to ``GRACEFUL_SHUTDOWN_SECONDS`` for in-flight requests to finish
    before the app's shutdown code runs. That is the "graceful shutdown".
    """
    settings = GatewaySettings()
    configure_logging("gateway", settings.log_level)
    uvicorn.run(
        create_app(settings),
        host=HOST,
        port=PORT,
        # None: uvicorn keeps its hands off logging, so its lines use our JSON setup.
        log_config=None,
        # Our middleware already logs each request once, with the correlation ID.
        access_log=False,
        timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_SECONDS,
    )


if __name__ == "__main__":
    main()
