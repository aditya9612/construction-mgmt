import asyncio
import os
import sys

# Ensure project root is in sys.path
PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from app.core.config import settings
from app.core.db import AsyncSessionLocal as async_session_maker
from app.db.init_db import ensure_default_super_admin
import app.main  # Ensures all models are loaded via FastAPI router definitions
from app.models.user import User, UserRole
from app.core.security import get_password_hash
from sqlalchemy import select


async def bootstrap_super_admin(interactive: bool = False):
    print("=== Super Admin Bootstrap ===")
    if not interactive and len(sys.argv) <= 1:
        print(f"Running automated bootstrap for default Super Admin ({settings.DEFAULT_SUPER_ADMIN_EMAIL})...")
        await ensure_default_super_admin()
        print("Super Admin bootstrap completed successfully.")
        return

    email = input(f"Enter Super Admin email [{settings.DEFAULT_SUPER_ADMIN_EMAIL}]: ").strip() or settings.DEFAULT_SUPER_ADMIN_EMAIL
    full_name = input(f"Enter full name [{settings.DEFAULT_SUPER_ADMIN_NAME}]: ").strip() or settings.DEFAULT_SUPER_ADMIN_NAME
    mobile = input(f"Enter mobile number [{settings.DEFAULT_SUPER_ADMIN_MOBILE}]: ").strip() or settings.DEFAULT_SUPER_ADMIN_MOBILE
    
    import getpass
    password = getpass.getpass("Enter secure password (leave empty to use default): ")
    if not password:
        password = settings.DEFAULT_SUPER_ADMIN_PASSWORD
    else:
        confirm_password = getpass.getpass("Confirm password: ")
        if password != confirm_password:
            print("Passwords do not match. Aborting.")
            return

    async with async_session_maker() as db:
        # Check if email already exists
        existing = await db.scalar(select(User).where(User.email == email))
        if existing:
            print(f"Error: User with email '{email}' already exists.")
            return
            
        # Create Super Admin
        user = User(
            email=email,
            full_name=full_name,
            mobile=mobile,
            hashed_password=get_password_hash(password),
            role=UserRole.ADMIN.value,
            is_active=True,
            is_super_admin=True,
            company_id=None,
        )
        db.add(user)
        await db.commit()
        print(f"Successfully created Super Admin: {email}")


if __name__ == "__main__":
    is_interactive = "--interactive" in sys.argv or "-i" in sys.argv
    asyncio.run(bootstrap_super_admin(interactive=is_interactive))
