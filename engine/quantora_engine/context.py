"""EngineContext: wires the engine's long-lived parts together; one instance per process."""

import asyncio
import json
import logging
import os
import threading
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime, tzinfo
from typing import Any
from zoneinfo import ZoneInfo

import psutil
from pydantic import ValidationError

from quantora_engine.analysis.cache import AnalysisCache
from quantora_engine.analysis.scan_task import SCAN_TASK, scan_handler
from quantora_engine.analysis.service import AnalysisService
from quantora_engine.analysis.task import COMPUTE_TASK, compute_handler
from quantora_engine.api.events import EventBus
from quantora_engine.core.errors import InstrumentBusy
from quantora_engine.core.paths import DataPaths
from quantora_engine.core.secrets import SecretStore
from quantora_engine.core.settings import LEGACY_UPDOWN, ProfileName, Settings, SettingsPatch
from quantora_engine.core.settings import NetworkMode as NetworkModeName
from quantora_engine.cost.ledger import Ledger
from quantora_engine.cost.manager import CostManager
from quantora_engine.data.calendar import SessionCalendar
from quantora_engine.data.coverage import CoverageRepo
from quantora_engine.data.exporter import EXPORT_TASK, export_handler
from quantora_engine.data.importer import IMPORT_TASK, drop_orphan_staging, import_handler
from quantora_engine.data.instruments import InstrumentRepo
from quantora_engine.data.providers.alpaca import AlpacaProvider
from quantora_engine.data.providers.base import Provider
from quantora_engine.data.providers.binance import BinanceProvider
from quantora_engine.data.symbols import SymbolUniverse
from quantora_engine.data.sync import (
    REFRESH_TASK,
    SYNC_TASK,
    refresh_handler,
    refresh_watchlists_on_launch,
    submit_refresh,
    sync_handler,
)
from quantora_engine.hardware.detector import HardwareInfo, detect_hardware, require_apple_silicon
from quantora_engine.hardware.monitor import (
    MetricsSample,
    SystemMonitor,
    default_sample_fn,
    metrics_payload,
)
from quantora_engine.llm.cache import LlmCache
from quantora_engine.llm.chatgpt_auth import ChatGptAuth
from quantora_engine.llm.client import LlmClient
from quantora_engine.models.evaluation import EVAL_TASK, evaluation_handler, interrupt_abandoned
from quantora_engine.models.install import INSTALL_TASK, install_handler
from quantora_engine.models.manager import ModelManager, sweep_run_dirs
from quantora_engine.models.sink import SqliteForecastSink
from quantora_engine.models.task import FORECAST_TASK, forecast_handler
from quantora_engine.net.gateway import MODEL_HOSTS, PROVIDER_HOSTS, EgressGateway, NetworkMode
from quantora_engine.net.llm_transport import make_llm_client
from quantora_engine.research.store import ResearchStore
from quantora_engine.resources.manager import ResourceManager
from quantora_engine.resources.pressure import PressureMachine
from quantora_engine.resources.profiles import PROFILES, Profile, suggest_profile
from quantora_engine.store import duckdb as market_store
from quantora_engine.store import sqlite as app_store
from quantora_engine.store.assistant import AssistantStore
from quantora_engine.store.duckdb import CACHE_SCHEMA_VERSION, MarketDB
from quantora_engine.store.forecasts import ForecastStore
from quantora_engine.store.scans import ScanRepo
from quantora_engine.store.sqlite import AppDB, AuditEntry
from quantora_engine.tasks.queue import TASK_RETENTION_DAYS, TaskQueue

log = logging.getLogger(__name__)

# Shutdown budget: the shell sends SIGTERM 5 s after asking the engine to stop. Tasks are
# told to stop as soon as shutdown is requested (`request_stop`), get this long after the
# HTTP server has drained to reach a checkpoint, then are cancelled with a short grace.
# Anything left is marked interrupted again by `recover()` at the next start.
# DuckDB work running in worker threads is interrupted when tasks are cancelled (a cancel
# can't stop a thread) and again when the store closes; closing then waits this long.
QUEUE_STOP_TIMEOUT_S = 1.5
QUEUE_CANCEL_GRACE_S = 0.5
DB_CHECKPOINT_TIMEOUT_S = 0.25
DB_CLOSE_TIMEOUT_S = 0.5
# Saving the analysis cache's recency at shutdown (best effort: it only steers eviction):
# the most each of the two flushes (`stop()`, `close()`) waits for the cache writer lane.
CACHE_FLUSH_TIMEOUT_S = 0.1
# How long deleting an instrument waits for its tasks to stop before giving up (409).
INSTRUMENT_STOP_TIMEOUT_S = 5.0


def _load_settings(db: AppDB) -> Settings:
    """Stored values over defaults. An invalid or unreadable stored value falls back to
    its default (logged by key only)."""
    stored: dict[str, Any] = {}
    for row in db.execute("SELECT key, value FROM settings"):
        if row["key"] not in Settings.model_fields:
            continue
        try:
            stored[row["key"]] = json.loads(row["value"])
        except (TypeError, ValueError):
            log.warning("Ignoring unreadable stored setting %s; using its default.", row["key"])
    legacy = stored.get("updown")
    if isinstance(legacy, str) and legacy in LEGACY_UPDOWN:
        stored["updown"] = LEGACY_UPDOWN[legacy]
    try:
        return Settings.model_validate(stored)
    except ValidationError as exc:
        bad = {str(err["loc"][0]) for err in exc.errors(include_input=False) if err["loc"]}
        log.warning("Ignoring invalid stored settings %s; using their defaults.", sorted(bad))
        return Settings.model_validate({k: v for k, v in stored.items() if k not in bad})


class EngineContext:
    def __init__(
        self,
        paths: DataPaths,
        app_db: AppDB,
        market_db: MarketDB,
        secrets: SecretStore,
        settings_cache: Settings,
        hardware: HardwareInfo,
        sample_fn: Callable[[], MetricsSample],
    ) -> None:
        self.paths = paths
        self.app_db = app_db
        self.market_db = market_db
        self.secrets = secrets
        self.settings_cache = settings_cache
        self.hardware = hardware
        self._settings_lock = threading.Lock()
        self._close_lock = threading.Lock()
        self._closed = False
        self._profile_lock = asyncio.Lock()  # one profile change at a time, end to end
        self._loop: asyncio.AbstractEventLoop | None = None
        # Fetch empty symbol lists on its own (going online, starting online, a new key).
        # `main` turns it on; off elsewhere, so tests never start network work by surprise.
        self.auto_symbol_lists = False
        self._background: set[asyncio.Task[Any]] = set()

        self.instruments = InstrumentRepo(market_db, app_db)
        self.symbols = SymbolUniverse(market_db)
        self.coverage = CoverageRepo(market_db)
        self.scans = ScanRepo(app_db)
        self.forecasts = ForecastStore(app_db)
        self.analysis_cache = AnalysisCache(
            market_db, lambda: self.effective_profile().analysis_cache_mb
        )
        self.analysis = AnalysisService(
            market_db, self.analysis_cache, self.instruments, self.coverage
        )

        self.rm = ResourceManager(self.effective_profile())
        self.pressure = PressureMachine()
        self.bus = EventBus()
        self.stock_preview_lock = asyncio.Lock()
        self.gateway = EgressGateway(
            app_db,
            lambda: NetworkMode(self.settings_cache.network_mode),
            PROVIDER_HOSTS,
            model_hosts=MODEL_HOSTS,
        )
        # One adapter per provider for the engine's lifetime (they keep rate-limit state).
        self.providers: dict[str, Provider] = {
            "binance": BinanceProvider(self.gateway),
            "alpaca": AlpacaProvider(self.gateway, secrets),
        }
        # AI: the Cost Manager always exists; the client is built on first use.
        self.cost = CostManager(
            Ledger(app_db, self._display_tz), lambda: self.settings_cache, self._publish_usage
        )
        self._llm: LlmClient | None = None
        # Set by `__main__`: how a token change reaches the shell, which keeps it in the Keychain.
        self.secret_sink: Callable[[dict[str, Any]], None] | None = None
        self.chatgpt = ChatGptAuth(
            self.gateway,
            secrets,
            lambda: self.secret_sink,
            audit=lambda name, removed: self.record_secret_change(name, removed=removed),
        )
        self._llm_http: Any = None
        self.queue = TaskQueue(app_db, self.rm, self.bus, {})
        self.queue.register(IMPORT_TASK, import_handler(self))
        self.queue.register(EXPORT_TASK, export_handler(self))
        self.queue.register(SYNC_TASK, sync_handler(self))
        self.queue.register(REFRESH_TASK, refresh_handler(self))
        self.queue.register(COMPUTE_TASK, compute_handler(self))
        self.queue.register(SCAN_TASK, scan_handler(self))
        self.queue.register(INSTALL_TASK, install_handler(self))
        self.models = ModelManager(self)
        self.models.sink = SqliteForecastSink(self.forecasts)
        self.queue.register(FORECAST_TASK, forecast_handler(self), resumable=False)
        self.queue.register(EVAL_TASK, evaluation_handler(self))
        self.research = ResearchStore(app_db)
        self.assistant = AssistantStore(app_db)
        # Imported here: the research tools import the API routes, which import this module.
        from quantora_engine.research.task import RESEARCH_TASK, research_handler

        self.queue.register(RESEARCH_TASK, research_handler(self))
        self.monitor = SystemMonitor(sample_fn)
        self.monitor.subscribe(self._on_sample)

    @classmethod
    def create(
        cls,
        paths: DataPaths,
        secrets: SecretStore,
        *,
        hardware: HardwareInfo | None = None,
        sample_fn: Callable[[], MetricsSample] | None = None,
    ) -> "EngineContext":
        """Open the stores and build the engine. Raises `UnsupportedHardware` on Intel Macs.

        `hardware` and `sample_fn` default to probing this Mac; tests pass fakes.
        """
        paths.ensure()
        if hardware is None:
            hardware = detect_hardware(data_dir=paths.root)
        require_apple_silicon(hardware)
        if sample_fn is None:
            ppid = os.getppid()  # the Tauri shell that spawned the engine
            sample_fn = default_sample_fn(app_pid=ppid if ppid > 1 else None, data_dir=paths.root)
        app_db = AppDB.open(paths.app_db, app_store.DEFAULT_MIGRATIONS)
        try:
            market_db = MarketDB.open(paths.market_db, paths.tmp, market_store.DEFAULT_MIGRATIONS)
            try:
                market_db.attach_cache(paths.cache / "analysis.duckdb", CACHE_SCHEMA_VERSION)
            except BaseException:
                market_db.close()
                raise
        except BaseException:
            app_db.close()
            raise
        return cls(paths, app_db, market_db, secrets, _load_settings(app_db), hardware, sample_fn)

    # -- lifecycle (called from the app lifespan, on the event loop) -------

    async def start(self) -> None:
        """Apply the profile's DuckDB limits, recover tasks, refresh watchlists if asked to,
        start the system monitor."""
        self._loop = asyncio.get_running_loop()
        try:
            await asyncio.to_thread(sweep_run_dirs, self.paths.model_tmp)
        except Exception:
            log.exception("Sweeping old forecast files failed.")
        await self._apply_duckdb_limits(self.rm.profile)
        await asyncio.to_thread(drop_orphan_staging, self.market_db)  # unfinished imports
        await asyncio.to_thread(self._prune_audit, self.settings_cache.audit_retention_days)
        self.queue.recover()
        try:
            await asyncio.to_thread(interrupt_abandoned, self)
        except Exception:
            log.exception("Marking abandoned evaluations interrupted failed.")
        try:  # housekeeping: a failure here must not turn into a crash and a restart loop
            await asyncio.to_thread(self.queue.prune_finished, TASK_RETENTION_DAYS)
        except Exception:
            log.exception("Pruning finished tasks failed; keeping them for now.")
        try:
            await refresh_watchlists_on_launch(self)  # never blocks startup if it fails
        except Exception:
            log.exception("Starting the launch-time watchlist refresh failed.")
        self.fill_symbol_lists_soon()
        psutil.cpu_percent(interval=None)  # the first reading is always 0.0; prime it
        self.monitor.start(self._loop)
        SessionCalendar.warm_async()  # fire and forget: a daemon thread, never awaited

    def request_stop(self) -> None:
        """Tell running tasks to stop now. Safe from any thread (the control channel calls
        it as soon as shutdown is requested, while the HTTP server drains)."""
        loop = self._loop
        try:
            self.models.kill_all()
        except Exception:
            log.exception("Killing model workers failed.")
        if loop is None:
            return
        try:
            loop.call_soon_threadsafe(self.queue.signal_shutdown)
        except RuntimeError:  # the loop has already closed
            pass

    def _display_tz(self) -> tzinfo:
        """The time zone day and month spending limits reset in."""
        choice = self.settings_cache.display_tz
        if choice == "utc":
            return UTC
        if choice == "local":
            return datetime.now().astimezone().tzinfo or UTC
        return ZoneInfo("America/New_York")

    def _publish_usage(self) -> None:
        """After a call is settled (always on the event loop): tell the app spend changed."""
        day, month = self.cost.spend("day"), self.cost.spend("month")
        self.bus.publish(
            "llm.usage",
            {
                "day_usd_micros": day.cost_micros,
                "month_usd_micros": month.cost_micros,
                "day_calls": day.calls,
                "month_calls": month.calls,
            },
        )

    @property
    def llm(self) -> LlmClient:
        """The language-model client, built on first use so nothing heavy loads before then."""
        if self._llm is None:
            self._llm_http = make_llm_client(self.gateway)
            self._llm = LlmClient(
                gateway=self.gateway,
                http_client=self._llm_http,
                cost=self.cost,
                cache=LlmCache(self.app_db),
                secrets=self.secrets,
                app_db=self.app_db,
                settings_getter=lambda: self.settings_cache,
                mode_getter=lambda: NetworkMode(self.settings_cache.network_mode),
                chatgpt=self.chatgpt,
            )
        return self._llm

    async def stop(self) -> None:
        """Stop the monitor, then the task queue, then end every event stream.

        Tasks still running at the queue's timeout have their DuckDB queries interrupted as
        they are cancelled; once the queue has stopped, any query still running is
        interrupted and new ones are refused, so `close()` doesn't wait on worker threads.
        Every step runs even if an earlier one fails; failures are logged.
        """
        try:
            await asyncio.wait_for(self.models.reap_all(), 0.2)
        except Exception:
            log.exception("Stopping model workers failed.")
        try:
            self.monitor.stop()
        except Exception:
            log.exception("Stopping the system monitor failed.")
        try:
            await asyncio.wait_for(self.chatgpt.aclose(), 0.5)  # a sign-in still waiting
        except Exception:
            log.exception("Stopping the ChatGPT sign-in failed.")
        for task in list(self._background):  # a symbol-list check still looking
            task.cancel()
        queue_in_time = False
        try:
            queue_in_time = await self.queue.shutdown(
                timeout_s=QUEUE_STOP_TIMEOUT_S,
                grace_s=QUEUE_CANCEL_GRACE_S,
                on_cancel=self.market_db.interrupt_running,
            )
        except Exception:
            log.exception("Stopping the task queue failed.")
        if queue_in_time:  # skipped when the budget is already spent on a stuck task
            try:  # before new queries are refused; bounded, a busy cache lane can't hold it
                await asyncio.wait_for(
                    asyncio.to_thread(self._flush_cache_touches), CACHE_FLUSH_TIMEOUT_S
                )
            except Exception:
                log.warning("Skipped saving the analysis cache recency at shutdown.")
        try:
            self.market_db.interrupt_all()
        except Exception:
            log.exception("Interrupting the running DuckDB queries failed.")
        try:
            await self.gateway.aclose()  # after the queue: tasks may still be mid-request
            if self._llm_http is not None:
                await self._llm_http.aclose()
        except Exception:
            log.exception("Closing the network gateway failed.")
        try:
            self.bus.close()
        except Exception:
            log.exception("Closing the event bus failed.")

    # -- instruments -------------------------------------------------------

    async def delete_instrument(self, instrument_id: int) -> int:
        """Delete an instrument and everything stored for it; returns the bars deleted.

        Its unfinished tasks (sync, import, export; running, paused, awaiting confirmation
        or interrupted) are cancelled first, and the delete waits for them to stop, so none
        writes its data back afterwards. Raises `instruments.busy` (409) if one doesn't stop
        within `INSTRUMENT_STOP_TIMEOUT_S`; the cancels stand, so a retry can go ahead.
        Call on the event loop thread.
        """
        task_ids = self.queue.unfinished_with("instrument_id", instrument_id)
        if task_ids and not await self.queue.stop_tasks(task_ids, INSTRUMENT_STOP_TIMEOUT_S):
            raise InstrumentBusy(
                "This instrument's sync or import is still stopping, so it wasn't removed.",
                hint="Try again in a moment.",
            )
        deleted = await asyncio.to_thread(self.instruments.delete, instrument_id)
        # The bars are gone, which is what counts. The cache is disposable, but ids can be
        # reused, so drop its chunks too; a failure here is logged, not raised.
        try:
            await asyncio.to_thread(self.analysis_cache.drop_instrument, instrument_id)
        except Exception:
            log.warning("Clearing a deleted instrument's analysis cache failed.", exc_info=True)
        return deleted

    # -- profile and pressure ----------------------------------------------

    def effective_profile(self) -> Profile:
        name = self.settings_cache.profile_override or suggest_profile(self.hardware.memsize_bytes)
        return PROFILES[name]

    def profile_status(self) -> dict[str, Any]:
        override = self.settings_cache.profile_override is not None
        return {"override": override, **asdict(self.rm.profile)}

    async def apply_profile(self, name: ProfileName | None) -> Profile:
        """The one way to change the profile: persist the override (audited), then apply
        the effective profile to the resource manager and DuckDB."""
        # Serialized, so concurrent changes can't leave DuckDB's limits out of step with
        # the resource manager's profile.
        async with self._profile_lock:
            self.update_settings(SettingsPatch(profile_override=name))
            profile = self.effective_profile()
            self.rm.set_profile(profile)
            await self.models.on_profile(profile)
            await self._apply_duckdb_limits(profile)
        log.info("Resource profile is now %s.", profile.name)
        return profile

    async def _apply_duckdb_limits(self, profile: Profile) -> None:
        # Waits (bounded) until no query is in flight, so never on the event loop thread. If
        # queries keep running, DuckDB keeps its previous limits (logged by apply_limits).
        await asyncio.to_thread(
            self.market_db.apply_limits, profile.duckdb_memory_mb, profile.duckdb_threads
        )

    def pressure_status(self) -> dict[str, Any]:
        signals = (
            asdict(self.pressure.signals)
            if self.monitor.latest is not None
            else {
                "swap_delta_60s": None,
                "compressed_delta_60s": None,
                "pageout_rate": None,
                "level": None,
            }
        )
        return {"state": self.pressure.state.value, **signals}

    def _on_sample(self, sample: MetricsSample) -> None:
        previous = self.pressure.state
        state = self.pressure.update(sample)
        if state is not previous:
            log.info("Memory pressure is now %s.", state.value)
            self.rm.on_pressure(state)
            loop = self._loop
            if loop is not None:
                loop.create_task(self.models.on_pressure(state))
            self.bus.publish("system.pressure", self.pressure_status())
        self.bus.publish(
            "system.metrics", {**metrics_payload(sample), "resources": self.rm.snapshot()}
        )

    # -- settings ----------------------------------------------------------

    def update_settings(self, patch: SettingsPatch) -> Settings:
        """Apply a partial update, persist it and return the new settings.

        The single place settings are written and audited. A `profile_override` change
        only takes effect through `apply_profile()`, which callers (PUT /settings) await
        after this, and a `network_mode` change takes effect only through `set_network_mode()`
        (PUT /settings calls it for that key and passes the rest here).
        """
        return self._apply_patch(patch)[0]

    def _apply_patch(self, patch: SettingsPatch) -> tuple[Settings, dict[str, object]]:
        """`update_settings`, also returning the changes that were really made."""
        with self._settings_lock:
            current = self.settings_cache.model_dump()
            changes = {k: v for k, v in patch.changes().items() if current[k] != v}
            if not changes:
                return self.settings_cache, {}
            updated = Settings.model_validate({**current, **changes})
            # Settings never hold secrets, so the new values are safe to audit.
            audit = AuditEntry("settings", "update", detail={"changes": changes})
            self.app_db.set_settings(changes, audit=audit)
            self.settings_cache = updated
        if "audit_retention_days" in changes:
            self._prune_audit(updated.audit_retention_days)
        return updated, changes

    # -- audit -------------------------------------------------------------

    def _prune_audit(self, days: int) -> None:
        """Drop audit entries older than the retention setting. Blocking (SQLite)."""
        removed = self.app_db.prune_audit(days)
        if removed:
            log.info("Removed %d audit entries older than %d days.", removed, days)

    def record_secret_change(self, name: str, *, removed: bool) -> None:
        """Audit a key being stored or removed: the secret's name only, never its value.
        Safe from any thread (the control channel calls it); a failure is logged."""
        action = "removed" if removed else "updated"
        try:
            self.app_db.audit("secrets", action, target=name)
        except Exception:
            log.exception("Could not audit that secret %s was %s.", name, action)
        loop = self._loop
        if not removed and name.startswith("alpaca.") and loop is not None:
            try:  # a new key makes Alpaca usable: fetch its list if it has none yet
                loop.call_soon_threadsafe(self.fill_symbol_lists_soon)
            except RuntimeError:  # the loop has already closed
                pass

    # -- symbol lists --------------------------------------------------------

    def fill_symbol_lists_soon(self) -> None:
        """When automatic symbol lists are on and Quantora is online, queue a fetch of the
        symbol list of every usable provider (Alpaca needs its key) that has none yet.
        Call on the event loop thread; the check itself runs in the background."""
        if not self.auto_symbol_lists or self._offline():
            return
        task = asyncio.get_running_loop().create_task(self._fill_symbol_lists())
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def _fill_symbol_lists(self) -> list[str]:
        try:
            missing = await asyncio.to_thread(self._providers_without_symbols)
            if self._offline():  # went offline while checking
                return []
            ids = [submit_refresh(self, provider_id) for provider_id in missing]
        except Exception:
            log.exception("Queueing the missing symbol lists failed.")
            return []
        if ids:
            log.info("Fetching the symbol list of %s.", ", ".join(missing))
        return ids

    def _providers_without_symbols(self) -> list[str]:
        """Usable providers whose symbol list is empty. Blocking (DuckDB)."""
        with self.market_db.cursor() as cur:
            listed = {
                row[0]
                for row in cur.execute("SELECT DISTINCT provider FROM symbol_universe").fetchall()
            }
        return [
            provider_id
            for provider_id in self.providers
            if provider_id not in listed and self._provider_usable(provider_id)
        ]

    def _provider_usable(self, provider_id: str) -> bool:
        if provider_id != "alpaca":
            return True
        return (
            self.secrets.get("alpaca.key_id") is not None
            and self.secrets.get("alpaca.secret_key") is not None
        )

    def _offline(self) -> bool:
        return NetworkMode(self.settings_cache.network_mode) is NetworkMode.OFFLINE

    async def background_idle(self) -> None:
        """Wait for the background symbol-list checks to finish (tests, shutdown)."""
        while self._background:
            await asyncio.gather(*list(self._background), return_exceptions=True)

    def set_network_mode(self, mode: NetworkModeName) -> Settings:
        """The one way to change the network mode: persist it (audited), abort requests in
        flight when going offline, and tell the UI. Call on the event loop thread."""
        settings, changes = self._apply_patch(SettingsPatch(network_mode=mode))
        if mode == "offline":
            self.gateway.go_offline()
        elif mode == "sync":
            self.gateway.cancel_mcp()
        if mode != "offline" and "network_mode" in changes:
            self.fill_symbol_lists_soon()
        if "network_mode" in changes:  # exactly one notice per real change
            log.info("Network mode is now %s.", mode)
            self.bus.publish(
                "engine.notice",
                {
                    "code": "network.mode_changed",
                    "level": "info",
                    "mode": mode,
                    "message": "Quantora is now offline and will send nothing."
                    if mode == "offline"
                    else f"Network mode is now {mode}.",
                },
            )
        return settings

    def _flush_cache_touches(self) -> None:
        """Save the analysis cache's recency. Best effort: never raises (after `stop()` the
        database refuses new queries, so this is skipped quietly)."""
        try:
            self.analysis_cache.flush_touches(lock_timeout=CACHE_FLUSH_TIMEOUT_S)
        except Exception:
            log.debug("Saving the analysis cache recency failed.", exc_info=True)

    def close(self) -> None:
        """Checkpoint and close the databases, in bounded time: the checkpoint is skipped if
        a write is still running (the WAL keeps the data) and queries still running are
        interrupted. Safe to call more than once."""
        with self._close_lock:
            if self._closed:
                return
            self._closed = True
            self._flush_cache_touches()
            try:
                try:
                    self.market_db.checkpoint(timeout=DB_CHECKPOINT_TIMEOUT_S)
                finally:
                    self.market_db.close(timeout=DB_CLOSE_TIMEOUT_S)
            finally:
                self.app_db.close()
            log.info("Databases closed.")
