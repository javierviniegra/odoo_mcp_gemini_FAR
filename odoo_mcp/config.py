"""Settings, read from environment variables (and an optional .env file)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    """Load KEY=VALUE lines from ENV_FILE or <project>/.env without overriding
    variables that are already set."""
    path = Path(os.environ.get("ENV_FILE") or PROJECT_DIR / ".env")
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _req(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required environment variable {name}")
    return value


def _list(name: str, default: str) -> list[str]:
    raw = os.environ.get(name, default)
    return [x.strip() for x in raw.split(",") if x.strip()]


DEFAULT_READ_MODELS = (
    "res.partner,crm.lead,crm.stage,sale.order,sale.order.line,account.move,"
    "product.product,product.template,stock.quant,project.project,project.task,"
    "project.task.type,project.tags,hr.employee,purchase.order,res.users,mail.activity"
)
DEFAULT_WRITE_MODELS = "project.task,crm.lead,res.partner"
# Never writable through the generic update tool, whatever the model.
DEFAULT_BLOCKED_FIELDS = (
    "id,create_uid,create_date,write_uid,write_date,company_id,company_ids,"
    "active,password,groups_id,share,message_ids,"
    "message_follower_ids,activity_ids,website_message_ids,access_token"
)


@dataclass(frozen=True)
class Settings:
    odoo_url: str  # e.g. https://mycompany.odoo.com
    odoo_db: str
    public_base_url: str  # public URL of THIS server, no trailing slash
    oauth_client_id: str  # pre-registered OAuth client entered in Gemini
    oauth_client_secret: str
    token_secret: str  # Fernet key used to encrypt codes and tokens
    redirect_uris: list[str] = field(default_factory=list)
    access_token_ttl: int = 3600
    refresh_token_ttl: int = 60 * 60 * 24 * 30
    allowed_models: list[str] = field(default_factory=list)  # readable models
    write_models: list[str] = field(default_factory=list)  # updatable models
    blocked_fields: list[str] = field(default_factory=list)
    enable_write_tools: bool = True


def load_settings() -> Settings:
    _load_dotenv()
    allowed = _list("ODOO_ALLOWED_MODELS", DEFAULT_READ_MODELS)
    write = _list("ODOO_WRITE_MODELS", DEFAULT_WRITE_MODELS)
    return Settings(
        odoo_url=_req("ODOO_URL").rstrip("/"),
        odoo_db=_req("ODOO_DB"),
        public_base_url=_req("PUBLIC_BASE_URL").rstrip("/"),
        oauth_client_id=_req("OAUTH_CLIENT_ID"),
        oauth_client_secret=_req("OAUTH_CLIENT_SECRET"),
        token_secret=_req("TOKEN_SECRET"),
        redirect_uris=_list(
            "OAUTH_REDIRECT_URIS",
            "https://vertexaisearch.cloud.google.com/oauth-redirect",  # Gemini Enterprise / Business
        ),
        access_token_ttl=int(os.environ.get("ACCESS_TOKEN_TTL", "3600")),
        refresh_token_ttl=int(os.environ.get("REFRESH_TOKEN_TTL", str(60 * 60 * 24 * 30))),
        allowed_models=sorted(set(allowed) | set(write)),
        write_models=write,
        blocked_fields=_list("ODOO_BLOCKED_FIELDS", DEFAULT_BLOCKED_FIELDS),
        enable_write_tools=os.environ.get("ENABLE_WRITE_TOOLS", "true").lower() != "false",
    )
