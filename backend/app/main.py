from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.mock_gateway import router as mock_gateway_router
from app.api.routes import router as api_router
from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.db.models import Base
from app.db.seed import seed_database
from app.db.session import AsyncSessionLocal, engine

settings = get_settings()
configure_logging(debug=settings.DEBUG)
logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize database schema and seed realistic data on first startup."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with AsyncSessionLocal() as session:
        await seed_database(session)

    logger.info("recon_agent_started", demo_mode=settings.DEMO_MODE, provider=settings.LLM_PROVIDER)
    yield
    await engine.dispose()


app = FastAPI(
    title="ReconAgent API",
    description="Autonomous Payment Reconciliation & Ops Agent powered by LangGraph + HITL",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)
app.include_router(mock_gateway_router)
