"""FastAPI application. Run locally:  python -m app.main
Website at http://127.0.0.1:8000 (after `npm run build` in frontend/), API docs at /docs."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from app.api.jobs import JobRunner, llm_client
from app.api.routes import router
from app.api.store import Store
from app.config import PROJECT_ROOT, get_settings

FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"


def create_app(llm_factory=None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        st = Store(get_settings().data_dir / "app.db")
        st.fail_interrupted()
        factory = llm_factory or (lambda: llm_client(st))
        app.state.store = st
        app.state.llm_factory = factory
        app.state.runner = JobRunner(st, llm_factory=factory)
        yield
        app.state.runner.shutdown()
        st.close()

    app = FastAPI(title="AI Data Analysis Platform", version="0.5.0", lifespan=lifespan)
    app.add_middleware(  # the Vite dev server of the frontend (Phase 6)
        CORSMiddleware,
        allow_origin_regex=r"^http://(localhost|127\.0\.0\.1)(:\d+)?$",
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(router)
    _serve_frontend(app)
    return app


def _serve_frontend(app: FastAPI) -> None:
    """Serve the built React app (frontend/dist) with a fallback to index.html for client-side routes."""
    root = FRONTEND_DIST.resolve()

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/") or path == "api":
            raise HTTPException(404, "not found")
        index = root / "index.html"
        if not index.exists():
            raise HTTPException(404, "frontend not built: run `npm run build` in the frontend folder")
        target = (root / path).resolve()
        if path and target.is_file() and target.is_relative_to(root):
            return FileResponse(target)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})


app = create_app()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="127.0.0.1", port=8000)
