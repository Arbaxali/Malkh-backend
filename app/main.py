import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import get_settings
from app.database import Base, SessionLocal, engine
from app.routers import admin, analytics, auth, billing, catalog, crm, operations, orders, whatsapp
from app.seed import run_seed

logging.basicConfig(
    level=logging.INFO,
    format='{"time":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s","message":"%(message)s"}',
)
logger = logging.getLogger("malkh")
settings = get_settings()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    logger.info("Initializing MALKH database schema and seed data...")
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        summary = run_seed(db)
        logger.info(f"Seed complete: {summary}")
    finally:
        db.close()
    yield


app = FastAPI(
    title=settings.APP_NAME,
    version="1.0.0",
    description="Modular FastAPI backend for MALKH — E-commerce, CRM, GST-aware Billing, Inventory, Traceability & WhatsApp Cloud API.",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health", tags=["Health"])
def health_check():
    return {
        "status": "ok",
        "service": settings.APP_NAME,
        "env": settings.APP_ENV,
        "database": "sqlite" if settings.DATABASE_URL.startswith("sqlite") else "postgresql",
        "payment_mode": "sandbox" if settings.payment_sandbox_mode else "live",
        "whatsapp_mode": "sandbox" if settings.whatsapp_sandbox_mode else "live",
        "email_mode": "sandbox" if settings.email_sandbox_mode else "live",
    }


prefix = settings.API_PREFIX
app.include_router(auth.router, prefix=prefix)
app.include_router(catalog.router, prefix=prefix)
app.include_router(orders.router, prefix=prefix)
app.include_router(crm.router, prefix=prefix)
app.include_router(billing.router, prefix=prefix)
app.include_router(operations.router, prefix=prefix)
app.include_router(whatsapp.router, prefix=prefix)
app.include_router(admin.router, prefix=prefix)
app.include_router(analytics.router, prefix=prefix)
