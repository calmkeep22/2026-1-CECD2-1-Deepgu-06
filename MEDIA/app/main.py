import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.health import router as health_router
from app.api.internal import router as internal_router
from app.api.stream import router as stream_router
from app.core.config import settings
from app.services.hls_service import monitor_processes
from app.services.demo_publisher_service import monitor_demo_publisher


@asynccontextmanager
async def lifespan(_app: FastAPI):
    monitor_thread = threading.Thread(target=monitor_processes, daemon=True)
    monitor_thread.start()
    demo_thread = threading.Thread(target=monitor_demo_publisher, daemon=True)
    demo_thread.start()
    yield


app = FastAPI(title=settings.app_name, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health_router)
app.include_router(internal_router)
app.include_router(stream_router)
