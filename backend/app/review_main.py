"""FastAPI entry point with invoice review and deletion routes."""

from backend.app.api.account_deletions import router as account_deletions_router
from backend.app.api.export_settings import router as export_settings_router
from backend.app.api.invoice_deletions import router as invoice_deletions_router
from backend.app.api.previews import router as previews_router
from backend.app.main import app

app.include_router(previews_router)
app.include_router(export_settings_router)
app.include_router(invoice_deletions_router)
app.include_router(account_deletions_router)