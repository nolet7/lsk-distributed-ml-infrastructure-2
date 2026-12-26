"""Run the model serving API with uvicorn."""

from __future__ import annotations

import uvicorn

from services.model_serving.config import get_settings


def main() -> None:
    settings = get_settings()
    uvicorn.run(
        "services.model_serving.app:app",
        host=settings.host,
        port=settings.port,
        factory=False,
    )


if __name__ == "__main__":
    main()
