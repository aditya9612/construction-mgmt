from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import AsyncSessionLocal


async def get_db_session() -> AsyncSession:
    """
    FastAPI dependency.
    Yields an `AsyncSession` per request.
    Automatically commits on exit if a transaction is still active.
    """
    async with AsyncSessionLocal() as session:
        try:
            yield session
            if session.in_transaction():
                await session.commit()
        except Exception:
            if session.in_transaction():
                await session.rollback()
            raise

