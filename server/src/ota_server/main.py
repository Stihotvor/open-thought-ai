"""FastAPI app factory. Run: uvicorn ota_server.main:app"""

import asyncio
import logging
from collections.abc import AsyncIterator, Sequence
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from datetime import datetime
from functools import partial
from zoneinfo import ZoneInfo

from fastapi import FastAPI

from .agent import LANGUAGE_NAMES
from .config import ENV_FILE, Settings, get_settings, model_env
from .db.check import RevisionMismatchError, check_startup
from .db.history_write import HistoryStore
from .db.retention import memory_days
from .db.settings import DbSettings
from .db.voice_settings import VoiceSettings, VoiceSettingsError, load_voice_settings
from .endpoints import EMBEDDINGS, ConfigError, voice_roles
from .gateway import router
from .hub.token_holder import TokenHolder, load_token_hash
from .live_settings import LiveSettings
from .logsetup import configure_logging, load_log_settings
from .mcp.config import McpServerConfig, load_servers
from .mcp.connect import checked_connect
from .mcp.managed import load_managed
from .mcp.policy import SafeConnectionPolicy
from .mcp.registry import McpRegistry
from .mcp.source import McpSource
from .mcp.toolfilter import HashToolFilter
from .memory.service import Memory
from .memory.store import QdrantStore, load_qdrant
from .pipeline import VoicePipeline, resolve_voice
from .providers import ModelClient, make_http_client
from .registry_sync_loop import build_records, registry_sync_loop
from .reply import ReplySource
from .retention_loop import retention_loop
from .session import echo
from .web import mount_web
from .web.audit_limit import summary_loop
from .web.auth_deps import write_failure_summaries

log = logging.getLogger(__name__)


def build_memory(settings: Settings, language: str, client: ModelClient) -> Memory | None:
    """The long-term memory, or None without OTA_QDRANT_URL."""
    config = load_qdrant(model_env())
    if config is None:
        return None
    if EMBEDDINGS not in client.roles:
        raise ConfigError("OTA_QDRANT_URL needs OTA_EMBEDDINGS_MODEL")
    store = QdrantStore(config, client.http, settings.device_id, client.roles[EMBEDDINGS].model)
    now = partial(datetime.now, ZoneInfo(settings.timezone))
    return Memory(client, store, LANGUAGE_NAMES[language], idle_s=settings.memory_idle_s, now=now)


async def start_reply_source(
    settings: Settings, voice: VoiceSettings, stack: AsyncExitStack
) -> ReplySource:
    """Echo, or the voice pipeline with its HTTP client. The stack closes the client."""
    if settings.pipeline != "voice":
        return echo
    roles = voice_roles(model_env(), voice.language)
    http = await stack.enter_async_context(make_http_client())
    client = ModelClient(roles, http)
    return VoicePipeline(
        client,
        voice.language,
        resolve_voice(settings, voice),
        voice.system_prompt,
        deadline_s=settings.turn_deadline_s,
        now=partial(datetime.now, ZoneInfo(settings.timezone)),
        memory=build_memory(settings, voice.language, client),
    )


async def start_mcp_sources(
    settings: Settings, stack: AsyncExitStack, managed: Sequence[McpServerConfig] = ()
) -> list[McpSource]:
    """The external MCP servers, shared by all sessions. The stack closes them (D10).

    The policy checks each host and adds the secret headers (D2), and the client connects only
    to the addresses that passed the check. The filter admits only
    pinned tools, with the pins from the servers file or from the web page (D3)."""
    configs = [*load_servers(settings.mcp_servers_file), *managed]
    policy = SafeConnectionPolicy(settings.allowed_hosts, environ=model_env)
    tool_filter = HashToolFilter({c.name: c.tools for c in configs})
    return await McpRegistry.start(
        configs, stack, policy=policy, tool_filter=tool_filter, connect=checked_connect(policy)
    )


@asynccontextmanager
async def retention_task(db_settings: DbSettings) -> AsyncIterator["asyncio.Task[None] | None"]:
    """The retention loop task, only when OTA_DATABASE_URL is set. Cancelled on exit."""
    if db_settings.database_url is None:
        yield None
        return
    task = asyncio.create_task(retention_loop(db_settings))
    try:
        yield task
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


@asynccontextmanager
async def registry_sync_task(
    settings: Settings, db_settings: DbSettings, application: FastAPI
) -> AsyncIterator["asyncio.Task[None] | None"]:
    """The registry sync loop, only when OTA_DATABASE_URL is set. Cancelled on exit."""
    if db_settings.database_url is None:
        yield None
        return
    managed = application.state.mcp_managed
    configs = [*load_servers(settings.mcp_servers_file), *managed]
    names = {config.name for config in managed}
    task = asyncio.create_task(
        registry_sync_loop(
            db_settings, lambda: build_records(configs, application.state.mcp_sources, names)
        )
    )
    try:
        yield task
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


@asynccontextmanager
async def audit_summary_task(application: FastAPI) -> AsyncIterator[None]:
    """The failed-login summary loop, only with the web pages. Writes what is left on exit."""
    auth = getattr(application.state, "auth", None)
    if auth is None:
        yield
        return
    stop = asyncio.Event()
    task = asyncio.create_task(summary_loop(partial(write_failure_summaries, auth), stop))
    try:
        yield
    finally:
        stop.set()
        await task


@asynccontextmanager
async def run_services(application: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()  # fail at startup on missing or invalid settings
    db_settings = DbSettings()  # type: ignore[call-arg]
    await asyncio.to_thread(check_startup)
    voice = await asyncio.to_thread(load_voice_settings, db_settings)
    application.state.voice_settings = voice
    log.info(
        "voice settings: source=%s updated_at=%s language=%s volume=%s",
        voice.source,
        voice.updated_at,
        voice.language,
        voice.volume,
    )
    application.state.token_holder = TokenHolder(
        await asyncio.to_thread(load_token_hash, db_settings, settings.device_token_sha256)
    )
    if db_settings.database_url is not None:
        application.state.history_store = HistoryStore(db_settings)
    async with AsyncExitStack() as stack:
        await stack.enter_async_context(retention_task(db_settings))
        await stack.enter_async_context(audit_summary_task(application))
        source = await start_reply_source(settings, voice, stack)
        application.state.reply_source = source
        memory = source.memory if isinstance(source, VoicePipeline) else None
        application.state.memory = memory  # memory.clear() forgets everything
        if db_settings.database_url is not None:  # the Settings page applies a save with it
            application.state.live_settings = LiveSettings(application, settings, db_settings)
        if memory is not None:
            await stack.enter_async_context(memory.running(partial(memory_days, db_settings)))
        managed = await asyncio.to_thread(
            load_managed, db_settings, load_servers(settings.mcp_servers_file)
        )
        application.state.mcp_managed = managed  # what runs now: the MCP page compares with it
        application.state.mcp_sources = await start_mcp_sources(settings, stack, managed)
        await stack.enter_async_context(registry_sync_task(settings, db_settings, application))
        yield


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncIterator[None]:
    """run_services, with each failure logged here: uvicorn keeps the first line only."""
    try:
        async with run_services(application):
            yield
    except (ConfigError, VoiceSettingsError, RevisionMismatchError) as exc:
        log.error("startup refused: %s", exc)
        raise
    except Exception:
        log.exception("lifespan failed")
        raise


def create_app(settings: Settings | None = None) -> FastAPI:
    configure_logging(load_log_settings(ENV_FILE))
    application = FastAPI(title="open-thought-ai server", lifespan=lifespan)
    application.include_router(router)
    mount_web(application, settings or get_settings())

    @application.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    return application


_app: FastAPI | None = None


def __getattr__(name: str) -> FastAPI:
    """`ota_server.main:app`, built on first use so that importing this module needs no settings."""
    global _app  # pylint: disable=global-statement
    if name != "app":
        raise AttributeError(name)
    if _app is None:
        _app = create_app()
    return _app
