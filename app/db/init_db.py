import asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core.db import async_engine
from app.db.base import *  # noqa: F403
from app.core.logger import logger


async def init_db(engine: AsyncEngine = async_engine) -> None:
    """
    Dev helper to verify DB connectivity.
    For schema changes, prefer Alembic migrations.
    """
    logger.info("Initializing database connection")

    try:
        async with engine.begin() as conn:
            await conn.execute(text("SELECT 1"))

        logger.info("Database connection successful")

    except Exception:
        logger.exception("Database initialization failed")
        raise


async def ensure_default_super_admin() -> None:
    """
    Automatically verifies and bootstraps the default Super Admin if none exists.
    Idempotent and safe to run on every application startup or redeployment.
    """
    from sqlalchemy import select, or_
    from app.core.config import settings
    from app.core.db import AsyncSessionLocal
    from app.core.security import get_password_hash
    from app.models.user import User, UserRole

    try:
        async with AsyncSessionLocal() as db:
            # Check if any super admin already exists or if the default email is registered
            stmt = select(User).where(
                or_(
                    User.is_super_admin == True,
                    User.email == settings.DEFAULT_SUPER_ADMIN_EMAIL,
                )
            ).limit(1)
            existing = await db.scalar(stmt)
            if existing:
                logger.info(
                    "Super admin already exists (id=%s, email=%s, is_super_admin=%s). Skipping auto-bootstrap.",
                    existing.id,
                    existing.email,
                    existing.is_super_admin,
                )
                return

            # Check if mobile number is already taken
            admin_mobile = settings.DEFAULT_SUPER_ADMIN_MOBILE
            if admin_mobile:
                mobile_stmt = select(User).where(User.mobile == admin_mobile).limit(1)
                existing_mobile = await db.scalar(mobile_stmt)
                if existing_mobile:
                    logger.warning(
                        "Mobile %s already in use by user id=%s. Default super admin created without mobile.",
                        admin_mobile,
                        existing_mobile.id,
                    )
                    admin_mobile = None

            super_admin = User(
                email=settings.DEFAULT_SUPER_ADMIN_EMAIL,
                full_name=settings.DEFAULT_SUPER_ADMIN_NAME,
                mobile=admin_mobile,
                hashed_password=get_password_hash(settings.DEFAULT_SUPER_ADMIN_PASSWORD),
                role=UserRole.ADMIN.value,
                is_active=True,
                is_super_admin=True,
                company_id=None,
            )
            db.add(super_admin)
            await db.commit()
            logger.info(
                "Successfully created default Super Admin (%s).",
                settings.DEFAULT_SUPER_ADMIN_EMAIL,
            )
    except Exception as exc:
        logger.warning(
            "Automatic super admin bootstrap deferred or skipped (e.g. pending migrations): %s",
            exc,
        )


if __name__ == "__main__":
    asyncio.run(init_db())