from contextlib import asynccontextmanager
import os
from app.api import router
from fastapi import FastAPI
from sqlalchemy import create_engine
from app.db import create_tables, sweep_interrupted



@asynccontextmanager
async def lifespan(app):
    url = os.environ.get("DATABASE_URL", "sqlite:///flowforge.db")
    engine = create_engine(url, connect_args={"check_same_thread": False})
    create_tables(engine)
    sweep_interrupted(engine)
    app.state.engine = engine
    yield
    engine.dispose()

app = FastAPI(lifespan=lifespan)
app.include_router(router)


