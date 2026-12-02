"""psycopg async can't run on Windows' default ProactorEventLoop; import this first on Windows."""
import asyncio
import sys

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
