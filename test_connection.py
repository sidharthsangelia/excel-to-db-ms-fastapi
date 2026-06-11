# test_connection.py

import asyncio
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy import text

DATABASE_URL = jnjkjkjnk

engine = create_async_engine(
    DATABASE_URL,
    connect_args={"ssl": "require"},
)

async def main():
    async with engine.connect() as conn:
        result = await conn.execute(text("SELECT NOW()"))
        print(result.scalar())

asyncio.run(main())