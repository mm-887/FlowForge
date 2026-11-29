from fastapi import Request

from app.db import DEV_USER



def get_engine(request: Request):
    """Get the SQLAlchemy engine for the current request."""
    return request.app.state.engine


def get_current_user():
    """Get the user"""
    return DEV_USER


def get_runtime():
    """Get the runtime for the current request."""
    return None  # Placeholder for actual runtime retrieval logic

