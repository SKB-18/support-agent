"""Launcher: python -m app.serve

Sets the event-loop policy *before* uvicorn builds its loop (matters on Windows, where psycopg async
can't use the default ProactorEventLoop). Also the container entrypoint.
"""
import os

import uvicorn

import app.winloop  # noqa: F401  (must be first)

if __name__ == "__main__":
    uvicorn.run("app.main:app", host=os.getenv("HOST", "0.0.0.0"), port=int(os.getenv("PORT", "8787")),
                loop="none", log_level=os.getenv("LOG_LEVEL", "info"))
