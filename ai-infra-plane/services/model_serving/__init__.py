"""OpenAI-compatible private model serving."""

from services.model_serving.app import create_app

__all__ = ["create_app"]
