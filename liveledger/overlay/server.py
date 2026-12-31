"""Small web server on this PC only. OBS shows its page as a browser source."""

import asyncio
import socket
import threading
import time
from pathlib import Path

import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from ..core.show import LiveState

HOST = "127.0.0.1"
FILES = Path(__file__).parent
NO_CACHE = {"Cache-Control": "no-store"}


def overlay_data(state: LiveState | None) -> dict:
    """What viewers may see. No cost, floor price or profit: only how full the goal bar is."""
    if state is None or state.ended:
        return {"live": False, "current": "", "next": [], "goal": None}
    goal = max(0, min(100, int(state.profit / state.goal * 100))) if state.goal > 0 else None
    return {
        "live": True,
        "current": state.current.title if state.current else "",
        "next": [item.title for item in state.upcoming[:2]],
        "goal": goal,
    }


class Overlay:
    def __init__(self, css_file: Path):
        self._css_file = css_file
        if not css_file.exists():
            css_file.write_bytes((FILES / "overlay.css").read_bytes())
        self._data = overlay_data(None)
        self._clients: set[WebSocket] = set()
        self._thread: threading.Thread | None = None
        self._server: uvicorn.Server | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self.port = 0

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, port: int) -> None:
        """Raises OSError when the port is taken. Port 0 picks a free one."""
        self.stop()
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            listener.bind((HOST, port))
        except OSError:
            listener.close()
            raise
        self.port = listener.getsockname()[1]
        # log_config=None: the packaged app has no console, and uvicorn's own log setup needs one.
        self._server = uvicorn.Server(uvicorn.Config(
            self._app(), log_config=None, ws="websockets-sansio", lifespan="off", timeout_graceful_shutdown=2,
        ))
        self._thread = threading.Thread(target=lambda: asyncio.run(self._serve(listener)), name="overlay", daemon=True)
        self._thread.start()
        deadline = time.monotonic() + 5
        while not self._server.started:
            if not self._thread.is_alive() or time.monotonic() > deadline:
                self.stop()
                raise OSError("The overlay server did not start")
            time.sleep(0.01)

    def stop(self) -> None:
        if self._thread:
            self._server.should_exit = True
            self._thread.join(5)
            self._thread = None

    def publish(self, state: LiveState | None) -> None:
        """Called from the app's own thread after every change."""
        data = overlay_data(state)
        if data == self._data:
            return
        self._data = data
        if self.running:
            asyncio.run_coroutine_threadsafe(self._broadcast(), self._loop)

    async def _serve(self, listener: socket.socket) -> None:
        self._loop = asyncio.get_running_loop()
        await self._server.serve(sockets=[listener])

    async def _broadcast(self) -> None:
        for client in list(self._clients):
            try:
                await client.send_json(self._data)
            except (RuntimeError, WebSocketDisconnect):
                self._clients.discard(client)

    def _app(self) -> FastAPI:
        app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
        # Other websites in your browser can reach 127.0.0.1 too. The host check stops them from
        # posing as this server, and the origin check stops them from reading the live data.
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=[HOST, "localhost"])
        origins = {f"http://{host}:{self.port}" for host in (HOST, "localhost")}

        @app.get("/")
        def page() -> FileResponse:
            return FileResponse(FILES / "page.html", headers=NO_CACHE)

        @app.get("/overlay.css")
        def style() -> FileResponse:
            return FileResponse(self._css_file, media_type="text/css", headers=NO_CACHE)

        @app.websocket("/ws")
        async def live(client: WebSocket) -> None:
            if client.headers.get("origin") not in origins:
                await client.close(1008)
                return
            await client.accept()
            self._clients.add(client)
            try:
                await client.send_json(self._data)
                while True:
                    await client.receive_text()  # the page sends nothing, this waits for the disconnect
            except WebSocketDisconnect:
                pass
            finally:
                self._clients.discard(client)

        return app
