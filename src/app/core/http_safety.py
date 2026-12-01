"""Request size limits and browser security headers.

Both are plain ASGI middleware, so streaming responses pass through untouched.
"""

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.services.documents import MAX_FILE_SIZE_BYTES

UPLOAD_PATH = "/api/v1/documents/upload"
# The file limit plus room for the multipart wrapping around it.
MAX_UPLOAD_REQUEST_BYTES = MAX_FILE_SIZE_BYTES + 1024 * 1024
MAX_REQUEST_BYTES = 256 * 1024

# Everything the built frontend needs comes from this origin. React sets inline
# style attributes, hence 'unsafe-inline' for styles only.
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
    "base-uri 'self'; form-action 'self'; frame-ancestors 'none'"
)
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}
# Development-only API docs load scripts from a CDN (disabled in production).
_NO_CSP_PATHS = ("/docs", "/redoc")


class BodySizeLimitMiddleware:
    """Refuse oversized requests before the application reads them."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        limit = (
            MAX_UPLOAD_REQUEST_BYTES
            if scope["path"] == UPLOAD_PATH
            else MAX_REQUEST_BYTES
        )
        headers = Headers(scope=scope)
        declared = headers.get("content-length")

        if declared is not None:
            # The server enforces that the body matches the declared length.
            if not declared.isdigit() or int(declared) > limit:
                await self._refuse(scope, receive, send)
                return
        elif "transfer-encoding" in headers:
            # No declared length: read up to the limit, then replay it.
            buffered: list[Message] = []
            size = 0
            more = True
            while more:
                message = await receive()
                buffered.append(message)
                size += len(message.get("body", b""))
                if size > limit:
                    await self._refuse(scope, receive, send)
                    return
                more = message.get("more_body", False)
            original_receive = receive

            async def replay() -> Message:
                return buffered.pop(0) if buffered else await original_receive()

            receive = replay

        await self.app(scope, receive, send)

    async def _refuse(self, scope: Scope, receive: Receive, send: Send) -> None:
        response = JSONResponse({"detail": "Request is too large."}, status_code=413)
        await response(scope, receive, send)


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS.items():
                    headers.setdefault(name, value)
                if not scope["path"].startswith(_NO_CSP_PATHS):
                    headers.setdefault(
                        "Content-Security-Policy", CONTENT_SECURITY_POLICY
                    )
            await send(message)

        await self.app(scope, receive, send_with_headers)
