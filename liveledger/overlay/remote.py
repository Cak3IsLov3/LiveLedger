"""Control the live show from a tablet or phone in the same home network."""

import asyncio
import ipaddress
import logging
import secrets
import socket
from collections.abc import Callable

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse

from .server import FILES, NO_CACHE, LocalServer

ANSWER_SECONDS = 10
CODE_LENGTH = 8
CODE_LETTERS = "abcdefghjkmnpqrstuvwxyz23456789"  # none that look alike, because people type it


def new_code() -> str:
    return "".join(secrets.choice(CODE_LETTERS) for _ in range(CODE_LENGTH))


def lan_address() -> str:
    """This PC's address in the home network. Raises OSError without one.

    shortcut: takes the network Windows sends internet traffic to, let the user choose if a VPN gets in the way.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect(("192.0.2.1", 9))  # sends nothing, only looks up the route
        address = probe.getsockname()[0]
    ip = ipaddress.ip_address(address)
    if not ip.is_private or ip.is_loopback or ip.is_link_local:
        raise OSError(f"{address} is not an address in a home network")
    return address


class Remote(LocalServer):
    """Unlike the overlay, other devices can reach this. Nothing is sent or done before the secret code is right."""

    def __init__(self, token: str, on_command: Callable[[dict, Callable[[dict], None]], None]):
        super().__init__({"live": False})
        self.token = token
        self._on_command = on_command  # called on the server's thread with a message and a way to answer it

    @property
    def origin(self) -> str:
        # Browsers leave port 80 out of the address and the Origin header.
        return f"http://{self.host}" + ("" if self.port == 80 else f":{self.port}")

    @property
    def url(self) -> str:
        # Not behind a #: a page that is already open does not load again when only that part changes.
        return f"{self.origin}/?code={self.token}"

    async def _ask(self, message: dict) -> dict:
        loop = asyncio.get_running_loop()
        answer = loop.create_future()

        def reply(result: dict) -> None:
            try:
                loop.call_soon_threadsafe(lambda: answer.done() or answer.set_result(result))
            except RuntimeError:  # the server has stopped in the meantime
                pass

        self._on_command(message, reply)
        try:
            return await asyncio.wait_for(answer, ANSWER_SECONDS)
        except TimeoutError:
            return {"error": "LiveLedger on the PC is busy. Check the item before you try again."}

    def _app(self) -> FastAPI:
        app = self._new_app([self.host])

        @app.get("/")
        def page(request: Request) -> FileResponse:
            logging.info("Remote page opened by %s, code in the address: %s", request.client.host, "code" in request.query_params)
            return FileResponse(FILES / "remote.html", headers=NO_CACHE | {"X-Frame-Options": "DENY"})

        @app.websocket("/ws")
        async def control(client: WebSocket) -> None:
            if client.headers.get("origin") != self.origin:
                await client.close(1008)
                return
            await client.accept()
            try:
                hello = await asyncio.wait_for(client.receive_json(), ANSWER_SECONDS)
                token = hello.get("token") if isinstance(hello, dict) else None
                if not isinstance(token, str) or not secrets.compare_digest(token.encode(), self.token.encode()):
                    await client.close(1008)
                    return
                self._clients.add(client)
                await client.send_json({"state": self._data})
                while True:
                    message = await client.receive_json()
                    if isinstance(message, dict):
                        await client.send_json({"answer": await self._ask(message)})
            except (WebSocketDisconnect, RuntimeError, TimeoutError):
                pass
            except (ValueError, KeyError):  # not JSON
                await client.close(1003)
            finally:
                self._clients.discard(client)

        return app

    def _message(self) -> dict:
        return {"state": self._data}
