"""ASGI entry point. Both deployment commands load exactly the same application."""

from backend.main import app

__all__ = ["app"]
