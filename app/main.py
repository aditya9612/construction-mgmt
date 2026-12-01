from datetime import datetime
from app.utils.timezone import get_naive_local_now
import logging
import time
import uuid
import os
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, Request
from fastapi.openapi.docs import (
    get_swagger_ui_html,
    get_swagger_ui_oauth2_redirect_html,
)
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from redis.exceptions import RedisError, ConnectionError as RedisConnectionError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
import asyncio
import json
from fastapi import WebSocket, WebSocketDisconnect

from jose import jwt, JWTError
from app.core.config import settings
from app.models.chat import ChatMessage, MessageStatus

from app.api.ai import router as ai_router
from app.api.auth import router as auth_router
from app.api.document import router as document_router
from app.api.equipment import router as equipment_router
from app.api.labour import router as labour_router
from app.api.material import router as material_router
from app.api.work_update import router as work_update_router
from app.api.project import (
    router as project_router,
    dsr_router,
    issues_router,
    work_progress_router,
    qc_router,
    safety_router,
    checklist_router,
    site_photo_router,
    drawing_router,
    site_request_router,
)
from app.api.client_payment import router as client_payment_router
from app.api.boq import router as boq_router
from app.api.user import router as user_router
from app.api.owner import router as owner_router
from app.api.master_data import router as master_router
from app.api.contractor import router as contractor_router
from app.api.expense import router as expense_router
from app.api.invoice import router as invoice_router
from app.api.final_measurement import router as final_measurement_router
from app.api.dashboard import router as dashboard_router
from app.api.billing import router as billing_router
from app.api.approval import router as approval_router
from app.api.work_order import router as work_order_router
from app.api.reports import router as reports_router
from app.api.cad import router as cad_router
from app.api.settings import router as settings_router
from app.api.alert import router as alert_router
from app.api.accountant import router as accountant_router
from app.api.vendor_bills import router as vendor_bills_router
from app.api.chat import router as chats_router
from app.api.quotation import router as quotation_router
from app.api.dummy_quotation import router as dummy_quotation_router
from app.api.agreement import router as agreement_router
from app.api.project_visualization import router as visualization_router
from app.api.attendance import router as attendance_router
from app.api.notification import router as notification_router
from app.api.payments import router as payments_router
from app.api.superadmin import router as superadmin_router, public_router as public_superadmin_router
from app.api.rbac import router as rbac_router
from app.cache.redis import create_redis_client
from app.core.config import settings
from app.core.db import AsyncSessionLocal, async_engine
from app.middlewares.rate_limiter import init_rate_limiter
from app.middlewares.rate_limiter import default_rate_limiter_dependency
from app.utils.helpers import AppError
from app.core.logger import setup_logger, setup_audit_logger
from fastapi.staticfiles import StaticFiles
from app.core.request_context import (
    set_request_id,
    get_request_id,
    init_request_permissions_cache,
    reset_request_permissions_cache,
)
from app.core.logger import logger
from app.middlewares.audit_logger import AuditLogMiddleware
from app.middlewares.security_headers import SecurityHeadersMiddleware
from fastapi import WebSocket, WebSocketDisconnect
from app.core.websocket_manager import manager
from app.core.redis_pubsub import RedisPubSub
import json

SLOW_API_THRESHOLD = 500


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logger()
    setup_audit_logger()

    app.state.redis = await create_redis_client(settings.REDIS_URL)
    try:
        await init_rate_limiter(app, app.state.redis)
    except (RedisError, OSError) as exc:
        logger.warning(
            f"Redis unavailable; continuing without Redis rate limiting. error={exc}"
        )
        app.state.rate_limiter = None
        if app.state.redis is not None:
            try:
                if hasattr(app.state.redis, "aclose"):
                    await app.state.redis.aclose()
                elif hasattr(app.state.redis, "close"):
                    await app.state.redis.close()
            except Exception:
                pass
        app.state.redis = None

    logger.info(
        "Application ready. Open in browser: http://localhost:%s  (docs: http://localhost:%s/docs)",
        settings.APP_PORT,
        settings.APP_PORT,
    )

    if settings.APP_HOST == "0.0.0.0":
        logger.info(
            "NOTE: Use http://localhost:%s (NOT http://0.0.0.0:%s)",
            settings.APP_PORT,
            settings.APP_PORT,
        )

    # Automatically ensure default super admin exists
    from app.db.init_db import ensure_default_super_admin
    await ensure_default_super_admin()

    recon_worker = None
    recon_task = None
    if settings.BILLING_RECONCILIATION_ENABLED:
        from app.workers.billing_reconciliation_worker import (
            BillingReconciliationWorker,
        )

        recon_worker = BillingReconciliationWorker(
            redis_client=getattr(app.state, "redis", None)
        )
        recon_task = asyncio.create_task(recon_worker.start())
        app.state.billing_recon_worker = recon_worker

    try:
        yield
    finally:
        if recon_worker is not None:
            await recon_worker.stop()
        if recon_task is not None:
            try:
                await asyncio.wait_for(recon_task, timeout=5.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                pass

        redis = getattr(app.state, "redis", None)
        if redis is not None:
            app.state.redis = None  # Idempotently clear reference before closing
            try:
                if hasattr(redis, "aclose"):
                    await redis.aclose()
                elif hasattr(redis, "close"):
                    await redis.close()
            except (RedisError, OSError) as exc:
                logger.warning(
                    "Error during Redis shutdown disconnect: %s: %s",
                    type(exc).__name__,
                    exc,
                )
            except RuntimeError as exc:
                if "Event loop is closed" in str(exc):
                    logger.debug("Redis close skipped: event loop already closed.")
                else:
                    logger.warning("RuntimeError during Redis shutdown: %s", exc)

        logger.info("Disposing SQLAlchemy async engine...")
        await async_engine.dispose()


def create_app() -> FastAPI:
    application = FastAPI(
        title=settings.APP_NAME,
        version="0.1.0",
        docs_url=None,
        redoc_url="/redoc",
        lifespan=lifespan,
    )

    @application.get("/docs", include_in_schema=False)
    async def custom_swagger_ui_html():
        return get_swagger_ui_html(
            openapi_url=application.openapi_url or "/openapi.json",
            title=f"{application.title} - Swagger UI",
            oauth2_redirect_url=application.swagger_ui_oauth2_redirect_url or "/docs/oauth2-redirect",
            swagger_js_url="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5.32.15/swagger-ui-bundle.js",
            swagger_css_url="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5.32.15/swagger-ui.css",
            swagger_ui_parameters={"filter": True},
        )

    @application.get("/docs/oauth2-redirect", include_in_schema=False)
    async def swagger_ui_redirect():
        return get_swagger_ui_oauth2_redirect_html()

    #  CORS CONFIG (MAIN FIX)
    origins = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:4200",
        "http://localhost:8081",
        "https://infrapilot.in",
        "https://infra-pilot.netlify.app",
        "https://infrapilot-testing.netlify.app",
    ]

    application.add_middleware(
        CORSMiddleware,
        allow_origins=origins,  # using defined list (NO override)
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Register Audit Logging Middleware as outermost wrapper possible (after CORS)
    application.add_middleware(AuditLogMiddleware)

    # Register Security Headers Middleware
    application.add_middleware(SecurityHeadersMiddleware)

    # Register GZip Middleware as the absolute outermost wrapper
    application.add_middleware(GZipMiddleware, minimum_size=settings.GZIP_MINIMUM_SIZE)

    os.makedirs("uploads", exist_ok=True)
    os.makedirs("uploads/profile", exist_ok=True)
    os.makedirs("uploads/qc", exist_ok=True)

    # chat uploads
    os.makedirs("uploads/chats/images", exist_ok=True)
    os.makedirs("uploads/chats/videos", exist_ok=True)
    os.makedirs("uploads/chats/files", exist_ok=True)
    os.makedirs("uploads/chats/voice", exist_ok=True)
    os.makedirs("uploads/chats/thumbnails", exist_ok=True)

    # voice task assignments
    os.makedirs("uploads/voice_instructions/raw", exist_ok=True)
    os.makedirs("uploads/voice_instructions/generated", exist_ok=True)
    os.makedirs("uploads/task_icons", exist_ok=True)

    os.makedirs("uploads/payments", exist_ok=True)

    from starlette.responses import Response

    class RestrictedStaticFiles(StaticFiles):
        BLOCKED_DIRECTORIES = {
            "task_requests",
        }

        async def get_response(self, path: str, scope):
            normalized = os.path.normpath(path).replace(os.sep, "/").replace("\\", "/").lstrip("/")
            if normalized.startswith(".."):
                return Response("Forbidden", status_code=403, media_type="text/plain")
            parts = normalized.split("/")
            if parts and parts[0].lower() in self.BLOCKED_DIRECTORIES:
                return Response(
                    "Direct static access to sensitive documents is forbidden. Use authenticated API endpoints.",
                    status_code=403,
                    media_type="text/plain",
                )
            return await super().get_response(path, scope)

    application.mount("/uploads", RestrictedStaticFiles(directory="uploads"), name="uploads")

    @application.middleware("http")
    async def log_requests(request: Request, call_next):
        request_id = str(uuid.uuid4())

        set_request_id(request_id)
        request.state.request_id = request_id
        perm_token = init_request_permissions_cache()

        start_time = time.time()

        logger.info(f"START method={request.method} path={request.url.path}")

        try:
            response = await call_next(request)

            process_time = round((time.time() - start_time) * 1000, 2)

            if process_time > SLOW_API_THRESHOLD:
                logger.warning(
                    f"SLOW API method={request.method} path={request.url.path} "
                    f"status={response.status_code} time={process_time}ms"
                )
            else:
                logger.info(
                    f"END method={request.method} path={request.url.path} "
                    f"status={response.status_code} time={process_time}ms"
                )

            response.headers["X-Request-ID"] = request_id
            return response

        except Exception:
            process_time = round((time.time() - start_time) * 1000, 2)

            logger.exception(
                f"ERROR method={request.method} path={request.url.path} "
                f"time={process_time}ms"
            )
            raise
        finally:
            reset_request_permissions_cache(perm_token)

    @application.middleware("http")
    async def track_user_activity(request: Request, call_next):
        response = await call_next(request)

        try:
            redis = request.app.state.redis

            # decode user from JWT manually
            auth = request.headers.get("Authorization")

            if auth and auth.startswith("Bearer "):
                token = auth.split(" ")[1]

                try:
                    payload = jwt.decode(
                        token, settings.JWT_SECRET, algorithms=["HS256"]
                    )

                    user_id = int(payload.get("sub"))

                    if user_id and redis:
                        await asyncio.gather(
                            redis.set(f"user:{user_id}:online", 1, ex=60),
                            redis.set(
                                f"user:{user_id}:last_seen",
                                get_naive_local_now().isoformat(),
                            ),
                        )

                except JWTError:
                    pass

        except Exception:
            pass

        return response

    def _cors_headers(req: Request) -> dict[str, str]:
        headers = {}
        origin = req.headers.get("origin")
        if origin and (origin in origins or "*" in origins):
            headers["Access-Control-Allow-Origin"] = origin
            headers["Access-Control-Allow-Credentials"] = "true"
        req_id = getattr(req.state, "request_id", None) or get_request_id()
        if req_id:
            headers["X-Request-ID"] = req_id
        return headers

    @application.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError):
        logger.warning(
            f"AppError status={exc.status_code} message={exc.message} path={request.url.path}"
        )
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.message},
            headers=_cors_headers(request),
        )

    @application.exception_handler(SQLAlchemyError)
    async def sqlalchemy_error_handler(request: Request, exc: SQLAlchemyError):
        logger.exception("database.error")
        return JSONResponse(
            status_code=500,
            content={"detail": "Database error"},
            headers=_cors_headers(request),
        )

    @application.exception_handler(Exception)
    async def global_exception_handler(request: Request, exc: Exception):
        logger.exception(f"Unhandled server error path={request.url.path}")
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal Server Error"},
            headers=_cors_headers(request),
        )

    @application.get("/health", tags=["health"])
    async def health():
        return {"status": "ok"}

    from app.api.health import router as advanced_health_router

    application.include_router(advanced_health_router)

    api_router = APIRouter(dependencies=[default_rate_limiter_dependency()])
    from app.api.project import qc_router, safety_router, checklist_router
    from app.api.payroll import router as payroll_router
    from app.api.journal import router as journal_router

    api_router.include_router(auth_router)
    api_router.include_router(user_router)
    api_router.include_router(rbac_router)
    api_router.include_router(project_router)
    api_router.include_router(qc_router)
    api_router.include_router(safety_router)
    api_router.include_router(checklist_router)
    api_router.include_router(site_photo_router)
    api_router.include_router(drawing_router)
    api_router.include_router(boq_router)
    api_router.include_router(client_payment_router)
    api_router.include_router(material_router)
    api_router.include_router(labour_router)
    api_router.include_router(master_router)
    api_router.include_router(equipment_router)
    api_router.include_router(document_router)
    api_router.include_router(site_request_router)
    api_router.include_router(chats_router)
    api_router.include_router(ai_router)
    api_router.include_router(owner_router)
    api_router.include_router(contractor_router)
    api_router.include_router(expense_router)
    api_router.include_router(vendor_bills_router)
    api_router.include_router(invoice_router)
    api_router.include_router(final_measurement_router)
    api_router.include_router(dashboard_router)
    api_router.include_router(billing_router)
    api_router.include_router(dsr_router)
    api_router.include_router(issues_router)
    api_router.include_router(approval_router)
    api_router.include_router(accountant_router)
    api_router.include_router(work_order_router)
    api_router.include_router(work_progress_router)
    api_router.include_router(quotation_router)
    api_router.include_router(dummy_quotation_router)
    api_router.include_router(reports_router)
    api_router.include_router(alert_router)
    api_router.include_router(cad_router)
    api_router.include_router(settings_router)
    api_router.include_router(agreement_router)
    api_router.include_router(visualization_router)
    api_router.include_router(attendance_router)
    api_router.include_router(notification_router)
    api_router.include_router(payroll_router)
    api_router.include_router(journal_router)
    api_router.include_router(work_update_router)
    api_router.include_router(payments_router)
    api_router.include_router(public_superadmin_router)
    api_router.include_router(superadmin_router)

    from app.api.saas_billing import router as saas_billing_router
    from app.api.po_workflow import router as po_workflow_router
    from app.api.inward import router as inward_router
    from app.api.outward import router as outward_router
    from app.api.daily_stock import router as daily_stock_router
    from app.api.cancellation import router as cancellation_router
    from app.api.inventory_reports import router as inventory_reports_router

    api_router.include_router(saas_billing_router)
    api_router.include_router(po_workflow_router)
    api_router.include_router(inward_router)
    api_router.include_router(outward_router)
    api_router.include_router(daily_stock_router)
    api_router.include_router(cancellation_router)
    api_router.include_router(inventory_reports_router)
    application.include_router(api_router, prefix="/api/v1")

    return application


app = create_app()


@app.websocket("/ws/{chat_id}")
async def websocket_endpoint(websocket: WebSocket, chat_id: int):

    token = websocket.query_params.get("token")

    if not token:
        await websocket.close()
        return

    try:
        payload = jwt.decode(token, settings.JWT_SECRET, algorithms=["HS256"])
        user_id = int(payload.get("sub"))
    except JWTError:
        await websocket.close()
        return

    await manager.connect(chat_id, websocket)

    redis = app.state.redis

    if not redis:
        await websocket.close()
        return

    #  add to active users
    await redis.sadd(f"chat:{chat_id}:online_users", user_id)

    #  send full active users list on connect
    users = await redis.smembers(f"chat:{chat_id}:online_users")
    await websocket.send_json(
        {"type": "active_users", "users": [int(u) for u in users]}
    )

    #  mark online + last seen
    await redis.set(f"user:{user_id}:online", 1, ex=60)
    await redis.set(f"user:{user_id}:last_seen", get_naive_local_now().isoformat())

    #  broadcast presence (online)
    await redis.publish(
        f"chat:{chat_id}",
        json.dumps({"type": "presence", "user_id": user_id, "status": "online"}),
    )

    #  heartbeat
    async def heartbeat():
        while True:
            await redis.set(f"user:{user_id}:online", 1, ex=60)
            await redis.set(
                f"user:{user_id}:last_seen", get_naive_local_now().isoformat()
            )
            await asyncio.sleep(30)

    heartbeat_task = asyncio.create_task(heartbeat())

    #  subscribe
    pubsub = redis.pubsub()
    await pubsub.subscribe(f"chat:{chat_id}", f"project:{chat_id}")

    async def redis_listener():
        async for message in pubsub.listen():
            if message["type"] != "message":
                continue

            data = json.loads(message["data"])

            if data.get("type") == "message":
                msg_id = data.get("message_id")
                if msg_id:
                    async with AsyncSessionLocal() as db:
                        msg = await db.get(ChatMessage, msg_id)
                        if msg and msg.status == MessageStatus.SENT:
                            msg.status = MessageStatus.DELIVERED
                            await db.commit()

                    await redis.publish(
                        f"chat:{chat_id}",
                        json.dumps(
                            {
                                "type": "delivered",
                                "chat_id": chat_id,
                                "message_id": msg_id,
                            }
                        ),
                    )

            await manager.broadcast(chat_id, data)

    async def websocket_listener():
        while True:
            await websocket.receive_text()

    redis_task = asyncio.create_task(redis_listener())
    ws_task = asyncio.create_task(websocket_listener())

    try:
        done, pending = await asyncio.wait(
            [redis_task, ws_task], return_when=asyncio.FIRST_COMPLETED
        )
        for task in pending:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        # Re-raise exceptions from completed tasks (like WebSocketDisconnect)
        for task in done:
            task.result()

    except WebSocketDisconnect:
        manager.disconnect(chat_id, websocket)

    except Exception:
        manager.disconnect(chat_id, websocket)

    finally:
        # stop heartbeat safely
        heartbeat_task.cancel()
        try:
            await heartbeat_task
        except:
            pass

        # remove from active users
        await redis.srem(f"chat:{chat_id}:online_users", user_id)

        # mark offline
        await redis.delete(f"user:{user_id}:online")

        # broadcast offline presence
        await redis.publish(
            f"chat:{chat_id}",
            json.dumps({"type": "presence", "user_id": user_id, "status": "offline"}),
        )

        # cleanup
        await pubsub.unsubscribe(f"chat:{chat_id}")
        await pubsub.close()
