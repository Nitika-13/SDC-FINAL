"""Test-only stand-in for FastAPI (the sandbox cannot install it). Real deployment uses the real FastAPI.
It supports only what app/main.py uses: FastAPI(), add_api_route(), get(), Request."""
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route


class FastAPI(Starlette):
    def __init__(self, **kw):
        super().__init__()

    def add_api_route(self, path, endpoint, methods=None, name=None, **kw):
        self.router.routes.append(Route(path, endpoint, methods=methods or ["GET"], name=name))

    def get(self, path):
        def deco(fn):
            async def ep(request):
                r = await fn()
                return r if hasattr(r, "status_code") else JSONResponse(r)
            self.add_api_route(path, ep, methods=["GET"])
            return fn
        return deco
