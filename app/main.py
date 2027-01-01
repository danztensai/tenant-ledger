"""Tenant Ledger API — multi-tenant, append-only money ledger."""
from fastapi import FastAPI


def create_app(database_url: str | None = None) -> FastAPI:
    app = FastAPI(title="Tenant Ledger", version="0.1.0")

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    return app


app = create_app()
