//! Engine lifecycle: start the engine, restart it with backoff when it exits unexpectedly,
//! and stop it on request. Every state change goes to a sink; the app forwards it as the
//! `engine://state` event.
//!
//! [`EngineState`] never carries the token. [`Supervisor::connection`] is the only way to get
//! `{port, token}`, and the app exposes it to its own `main` webview only.
//!
//! Secrets come from a source function (the Keychain in the app) that is read once on every
//! start, so a restarted engine always gets the current key. [`Supervisor::key_changed`]
//! brings a running engine up to date after the key changed; a change that lands while an
//! engine is starting is caught up once it is ready (and only then is the source read again).
//!
//! Like [`crate::engine`], this module has no Tauri types, so it runs under plain
//! `cargo test`. It needs a Tokio runtime: in the app that is `tauri::async_runtime`.

use std::fmt;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex, MutexGuard, PoisonError};
use std::time::Duration;

use serde::Serialize;
use tokio::task::JoinHandle;
use tokio::time::Instant;

use crate::engine::{Engine, EngineConfig, EngineErrorLine, EngineProcess, SecretMap, StartError};

/// Restarts after an unexpected exit. With the start that failed, that is at most 5 tries.
pub const MAX_RESTARTS: u32 = 4;

/// Engine startup errors that no retry can fix: they go straight to `Failed`. Every other
/// refusal, unknown codes included, uses the backoff. `store.locked` in particular is
/// transient: a previous engine may still be inside its 7 s shutdown budget.
pub const FINAL_ERROR_CODES: &[&str] = &[
    "store.migration_failed",
    "hardware.unsupported",
    "control.bad_init",
];

/// The wait before restart `attempt` (1-based): 1, 2, 4 and 8 units, then `None` (give up).
pub fn backoff(attempt: u32, unit: Duration) -> Option<Duration> {
    match attempt {
        1..=MAX_RESTARTS => Some(unit * (1 << (attempt - 1))),
        _ => None,
    }
}

/// The engine's lifecycle state, as sent in the `engine://state` event. It carries no token
/// and no secret.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(tag = "state", rename_all = "snake_case")]
pub enum EngineState {
    Starting,
    Ready {
        port: u16,
    },
    /// Restart `attempt` (1-based) begins in `in_ms` milliseconds.
    Restarting {
        attempt: u32,
        in_ms: u64,
    },
    /// No more automatic restarts. The UI offers "Restart engine" and "Open logs".
    Failed {
        error: Option<EngineErrorLine>,
    },
    Stopped,
}

/// What the app's own webview needs to talk to the engine.
#[derive(Clone, PartialEq, Eq, Serialize)]
pub struct EngineConnection {
    pub port: u16,
    pub token: String,
}

impl fmt::Debug for EngineConnection {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("EngineConnection")
            .field("port", &self.port)
            .finish_non_exhaustive()
    }
}

#[derive(Debug, Clone)]
pub struct SupervisorConfig {
    pub engine: EngineConfig,
    /// The backoff unit: restarts wait 1, 2, 4 and 8 of these.
    pub backoff_unit: Duration,
    /// An engine that stayed up this long before exiting starts a fresh run of restarts.
    pub stable_after: Duration,
}

impl SupervisorConfig {
    pub fn new(engine: EngineConfig) -> Self {
        Self {
            engine,
            backoff_unit: Duration::from_secs(1),
            stable_after: Duration::from_secs(60),
        }
    }
}

/// Receives every state change. It runs while the supervisor's state lock is held, so it
/// must not call back into the [`Supervisor`] (that would deadlock); emitting an event is fine.
type Sink = Box<dyn Fn(&EngineState) + Send + Sync>;

/// Reads the engine's secrets (it may block, e.g. on a Keychain prompt).
type SecretSource = Arc<dyn Fn() -> SecretMap + Send + Sync>;

/// The longest a single `secret.update` write may take before the sync gives up (an engine
/// that stopped reading stdin is being restarted anyway, and the next start reads the source).
const SECRET_SEND_LIMIT: Duration = Duration::from_secs(2);

struct Shared {
    state: EngineState,
    engine: Option<Arc<Engine>>,
    /// The process of an engine that is still starting (before READY), so a stop can wait
    /// for it to be gone even if the start was aborted half-way.
    starting: Option<EngineProcess>,
    task: Option<JoinHandle<()>>,
    /// The secrets the current engine holds: its `init` secrets plus the updates sent since.
    sent: SecretMap,
    closed: bool,
    /// Bumped by every `restart` and `shutdown`. A run task only changes the state while its
    /// own epoch is current, so a run that is being stopped can never emit `Ready` (or
    /// anything else) over the state its stopper already announced.
    epoch: u64,
}

struct Inner {
    cfg: SupervisorConfig,
    sink: Sink,
    secrets: SecretSource,
    /// Serializes "read the source, send the differences", so a stale read never overwrites
    /// a newer one in the engine.
    secret_sync: tokio::sync::Mutex<()>,
    /// Bumped after every key change ([`Supervisor::key_changed`]); a start compares it
    /// before and after to decide whether its engine needs a catch-up sync.
    key_generation: AtomicU64,
    shared: Mutex<Shared>,
}

impl Inner {
    fn lock(&self) -> MutexGuard<'_, Shared> {
        self.shared.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// Set and emit under the lock, so emitted states keep their order.
    fn set_state(&self, state: EngineState) {
        let mut shared = self.lock();
        Self::set_locked(&self.sink, &mut shared, state);
    }

    /// [`Inner::set_state`] for the run of `epoch`: `false` (and nothing emitted) once that
    /// run has been superseded by a restart or a shutdown.
    fn set_state_for(&self, epoch: u64, state: EngineState) -> bool {
        let mut shared = self.lock();
        if shared.epoch != epoch {
            return false;
        }
        Self::set_locked(&self.sink, &mut shared, state);
        true
    }

    fn set_locked(sink: &Sink, shared: &mut Shared, state: EngineState) {
        sink(&state);
        shared.state = state;
    }
}

/// Owns the engine and its restart loop. Lifecycle calls (`start`, `restart`, `shutdown`)
/// are serialized; after `shutdown` the supervisor stays stopped.
pub struct Supervisor {
    inner: Arc<Inner>,
    ops: tokio::sync::Mutex<()>,
}

impl Supervisor {
    /// `secrets` is read (on a blocking thread) before every start and by
    /// [`Supervisor::sync_secrets`]. `sink` gets every state change, in order. It is called
    /// under the state lock and must not call back into the supervisor.
    pub fn new(
        cfg: SupervisorConfig,
        secrets: impl Fn() -> SecretMap + Send + Sync + 'static,
        sink: impl Fn(&EngineState) + Send + Sync + 'static,
    ) -> Self {
        Self {
            inner: Arc::new(Inner {
                cfg,
                sink: Box::new(sink),
                secrets: Arc::new(secrets),
                secret_sync: tokio::sync::Mutex::new(()),
                key_generation: AtomicU64::new(0),
                shared: Mutex::new(Shared {
                    state: EngineState::Starting,
                    engine: None,
                    starting: None,
                    task: None,
                    sent: SecretMap::new(),
                    closed: false,
                    epoch: 0,
                }),
            }),
            ops: tokio::sync::Mutex::new(()),
        }
    }

    /// Start the engine (and its restart loop) unless it is already running or the
    /// supervisor was shut down.
    pub async fn start(&self) {
        let _ops = self.ops.lock().await;
        let mut shared = self.inner.lock();
        if !shared.closed && shared.task.is_none() {
            let epoch = shared.epoch;
            shared.task = Some(tokio::spawn(run(Arc::clone(&self.inner), epoch, false)));
        }
    }

    /// Stop whatever is running and start again with a fresh attempt counter
    /// (the UI's "Restart engine"). `Starting` is emitted and the connection withdrawn at
    /// once, before the old engine is stopped, so the UI goes inert immediately and
    /// [`Supervisor::connection`] never hands out the old port and token.
    pub async fn restart(&self) {
        let _ops = self.ops.lock().await;
        let engine = {
            let mut shared = self.inner.lock();
            if shared.closed {
                return;
            }
            shared.epoch += 1;
            Inner::set_locked(&self.inner.sink, &mut shared, EngineState::Starting);
            shared.engine.take()
        };
        self.stop_current(engine).await;
        let mut shared = self.inner.lock();
        if !shared.closed {
            let epoch = shared.epoch;
            shared.task = Some(tokio::spawn(run(Arc::clone(&self.inner), epoch, true)));
        }
    }

    /// Cancel any pending restart, stop the engine (bounded by its shutdown deadlines) and
    /// emit `Stopped`. Idempotent; nothing starts afterwards.
    ///
    /// `closed` is set and the restart loop aborted *before* waiting for a `restart` in
    /// progress, so that restart starts no new engine and quitting is bounded by one
    /// engine stop (7 s), not two.
    pub async fn shutdown(&self) {
        let (already, task) = {
            let mut shared = self.inner.lock();
            shared.epoch += 1;
            (
                std::mem::replace(&mut shared.closed, true),
                shared.task.take(),
            )
        };
        if let Some(task) = task {
            task.abort();
            let _ = task.await;
        }
        let _ops = self.ops.lock().await;
        self.stop_current(None).await;
        if !already {
            self.inner.set_state(EngineState::Stopped);
        }
    }

    pub fn state(&self) -> EngineState {
        self.inner.lock().state.clone()
    }

    /// `{port, token}` while the engine is ready, else `None`.
    pub fn connection(&self) -> Option<EngineConnection> {
        let shared = self.inner.lock();
        match (&shared.state, &shared.engine) {
            (EngineState::Ready { .. }, Some(engine)) => Some(EngineConnection {
                port: engine.port(),
                token: engine.token().to_owned(),
            }),
            _ => None,
        }
    }

    /// Re-read the secret source and send `secret.update` for every name whose value differs
    /// from what the running engine holds (`null` for a removed name). Without a running
    /// engine this does nothing: the next start reads the source.
    pub async fn sync_secrets(&self) {
        sync_secrets(&self.inner).await;
    }

    /// The key in the source changed (stored or removed; call it after the write, also a
    /// failed one). Marks the change for an engine that is starting right now, then brings a
    /// running engine up to date.
    pub async fn key_changed(&self) {
        self.inner.key_generation.fetch_add(1, Ordering::SeqCst);
        sync_secrets(&self.inner).await;
    }

    /// The running engine's process id (diagnostics and tests).
    pub fn engine_pid(&self) -> Option<u32> {
        self.inner.lock().engine.as_ref().map(|engine| engine.pid())
    }

    /// Abort the restart loop, then shut the engine down (`engine`, already taken out of the
    /// shared state, or the one still there) and drop it at once. When the loop was aborted
    /// mid-start, the half-started engine's group is killed and waited for (at most
    /// `kill_after`), so the next engine never meets its database locks.
    async fn stop_current(&self, engine: Option<Arc<Engine>>) {
        let task = self.inner.lock().task.take();
        if let Some(task) = task {
            task.abort();
            let _ = task.await;
        }
        let starting = self.inner.lock().starting.take();
        if let Some(process) = starting {
            let limit = self.inner.cfg.engine.kill_after;
            if !process.kill_and_wait(limit).await {
                eprintln!("quantora: a starting engine was not reaped within {limit:?}");
            }
        }
        let engine = engine.or_else(|| self.inner.lock().engine.take());
        if let Some(engine) = engine {
            let status = engine.shutdown().await;
            eprintln!("quantora: engine stopped ({})", describe_exit(status));
        }
    }
}

/// One run: start, wait for an exit, back off, start again, until the tries run out or an
/// orderly stop aborts the task. `epoch` is the run's own (see [`Shared::epoch`]); once it is
/// superseded the run emits nothing more and ends. `announced`: the caller already emitted
/// the first `Starting`.
async fn run(inner: Arc<Inner>, epoch: u64, announced: bool) {
    let unit = inner.cfg.backoff_unit;
    let mut attempt = 0;
    let mut announce = !announced;
    loop {
        if announce && !inner.set_state_for(epoch, EngineState::Starting) {
            return;
        }
        announce = true;
        let generation = inner.key_generation.load(Ordering::SeqCst);
        let secrets = load_secrets(&inner).await;
        let sent = secrets.clone();
        let track = Arc::clone(&inner);
        let started = Engine::start_with(inner.cfg.engine.clone(), secrets, move |process| {
            track.lock().starting = Some(process);
        })
        .await;
        if started.is_err() {
            inner.lock().starting = None; // a failed start reaps its own process
        }
        let failure = match started {
            Ok(engine) => {
                let engine = Arc::new(engine);
                {
                    let mut shared = inner.lock();
                    if shared.epoch != epoch {
                        // Superseded between READY and here (an abort only lands at an
                        // await). Leave the process in `starting`: the restart or shutdown
                        // that superseded this run reaps it in `stop_current` (kill, then
                        // wait for the exit) before anything new starts. Dropping the
                        // engine signals its group.
                        return;
                    }
                    shared.starting = None;
                    shared.engine = Some(Arc::clone(&engine));
                    shared.sent = sent;
                }
                // A key change that landed after this start read the source may have reached
                // no engine (its own sync ran before this engine was published): catch up
                // before the UI is told the engine is ready. Unchanged: no second read.
                if inner.key_generation.load(Ordering::SeqCst) != generation {
                    sync_secrets(&inner).await;
                }
                if !inner.set_state_for(
                    epoch,
                    EngineState::Ready {
                        port: engine.port(),
                    },
                ) {
                    return;
                }
                let up = Instant::now();
                let status = engine.wait_exit().await;
                // An orderly stop aborts this task first, so reaching here means a crash.
                {
                    let mut shared = inner.lock();
                    if shared
                        .engine
                        .as_ref()
                        .is_some_and(|current| Arc::ptr_eq(current, &engine))
                    {
                        shared.engine = None;
                    }
                }
                drop(engine); // promptly: its Drop signals the (now empty) process group
                eprintln!(
                    "quantora: engine exited unexpectedly ({})",
                    describe_exit(status)
                );
                if up.elapsed() >= inner.cfg.stable_after {
                    attempt = 0;
                }
                crashed()
            }
            Err(StartError::Exited {
                error: Some(error), ..
            }) => {
                eprintln!("quantora: engine refused to start ({})", error.code);
                if FINAL_ERROR_CODES.contains(&error.code.as_str()) {
                    inner.set_state_for(epoch, EngineState::Failed { error: Some(error) });
                    return;
                }
                error
            }
            Err(err) => {
                let error = start_failure(&err);
                eprintln!("quantora: engine failed to start ({})", error.code);
                error
            }
        };
        attempt += 1;
        match backoff(attempt, unit) {
            Some(wait) => {
                let in_ms = u64::try_from(wait.as_millis()).unwrap_or(u64::MAX);
                if !inner.set_state_for(epoch, EngineState::Restarting { attempt, in_ms }) {
                    return;
                }
                tokio::time::sleep(wait).await;
            }
            None => {
                inner.set_state_for(
                    epoch,
                    EngineState::Failed {
                        error: Some(failure),
                    },
                );
                return;
            }
        }
    }
}

async fn load_secrets(inner: &Inner) -> SecretMap {
    let source = Arc::clone(&inner.secrets);
    tokio::task::spawn_blocking(move || source())
        .await
        .unwrap_or_else(|_| {
            eprintln!("quantora: reading the secrets failed; starting without them");
            SecretMap::new()
        })
}

async fn sync_secrets(inner: &Inner) {
    let _sync = inner.secret_sync.lock().await;
    let fresh = load_secrets(inner).await;
    let (engine, sent) = {
        let shared = inner.lock();
        (shared.engine.clone(), shared.sent.clone())
    };
    let Some(engine) = engine else { return };
    let mut names: Vec<&str> = sent.names().chain(fresh.names()).collect();
    names.sort_unstable();
    names.dedup();
    for name in names {
        let value = fresh.get(name);
        if sent.get(name) == value {
            continue;
        }
        let send = engine.send_secret(name, value.map(str::to_owned));
        if !matches!(
            tokio::time::timeout(SECRET_SEND_LIMIT, send).await,
            Ok(Ok(()))
        ) {
            eprintln!("quantora: could not send secret {name} to the engine");
            return; // the engine is gone or stuck; its next start reads the source
        }
    }
    let mut shared = inner.lock();
    if shared
        .engine
        .as_ref()
        .is_some_and(|current| Arc::ptr_eq(current, &engine))
    {
        shared.sent = fresh;
    }
}

const LOGS_HINT: &str = "Open the logs for details, then restart the engine.";

fn shell_error(code: &str, message: &str) -> EngineErrorLine {
    EngineErrorLine {
        code: code.to_owned(),
        message: message.to_owned(),
        hint: Some(LOGS_HINT.to_owned()),
    }
}

fn crashed() -> EngineErrorLine {
    shell_error(
        "shell.engine_crashed",
        "The engine stopped unexpectedly and could not be restarted.",
    )
}

fn start_failure(err: &StartError) -> EngineErrorLine {
    match err {
        StartError::Timeout => shell_error(
            "shell.engine_timeout",
            "The engine did not become ready in time.",
        ),
        StartError::Spawn(_) => {
            shell_error("shell.engine_spawn", "The engine could not be started.")
        }
        StartError::Exited { .. } => crashed(),
    }
}

fn describe_exit(status: std::process::ExitStatus) -> String {
    use std::os::unix::process::ExitStatusExt;
    match (status.code(), status.signal()) {
        (Some(code), _) => format!("code {code}"),
        (None, Some(signal)) => format!("signal {signal}"),
        _ => "unknown status".to_owned(),
    }
}
