from pathlib import Path

import aiosqlite
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver


class SqliteCheckpointerManager:
    """Dedicated async SQLite checkpoint manager for LangGraph (data/checkpoints.db, WAL mode).

    Strictly isolated from invariant_ops.db business tables (REQ-503 / data-model.md §3).
    """

    def __init__(self, db_path: str | Path = "data/checkpoints.db") -> None:
        self.db_path = Path(db_path)
        self._conn: aiosqlite.Connection | None = None
        self.saver: AsyncSqliteSaver | None = None

    async def open(self) -> AsyncSqliteSaver:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = await aiosqlite.connect(str(self.db_path))
        try:
            await conn.execute("PRAGMA journal_mode=WAL;")
            await conn.execute("PRAGMA busy_timeout=5000;")
            saver = AsyncSqliteSaver(conn)
            await saver.setup()
        except Exception:
            await conn.close()
            raise
        self._conn = conn
        self.saver = saver
        return saver

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None
            self.saver = None

    async def __aenter__(self) -> AsyncSqliteSaver:
        return await self.open()

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.close()
