"""Serve the built research workspace and API together on loopback."""
from pathlib import Path

import uvicorn
from fastapi import HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from dynaloop.interaction.api import create_app


def workspace():
    dist = Path(__file__).resolve().parents[1] / "frontend" / "dist"
    if not (dist / "index.html").is_file():
        raise SystemExit("Build the frontend first: npm --prefix frontend run build")
    app = create_app()
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{route:path}", include_in_schema=False)
    def page(route: str):
        if route.split("/", 1)[0] == "api":
            raise HTTPException(404)
        return FileResponse(dist / "index.html", headers={"Cache-Control": "no-cache"})

    return app


if __name__ == "__main__":
    uvicorn.run(workspace(), host="127.0.0.1", port=8000)
