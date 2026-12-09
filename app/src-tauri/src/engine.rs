//! Engine supervisor: spawns `python -m quantora_engine`, does the stdin `init` handshake,
//! waits for `READY port=N` on stdout, and stops the engine with an escalating shutdown.
//!
//! The engine runs in its own process group so that SIGTERM/SIGKILL reach anything it
//! started. The token and secrets travel only on the engine's stdin (the `init` and
//! `secret.update` lines, see `engine/quantora_engine/core/control.py`); they never appear
//! in argv, the environment, `Debug` output or error text.
//!
//! This module has no Tauri types so it can be tested with plain `cargo test`.

use std::collections::{BTreeMap, VecDeque};
use std::fmt;
use std::io;
use std::os::unix::process::{CommandExt, ExitStatusExt};
use std::path::{Path, PathBuf};
use std::process::{ExitStatus, Stdio};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use nix::sys::signal::{Signal, killpg};
use nix::unistd::Pid;
use serde::{Deserialize, Serialize};
use tokio::io::{AsyncBufReadExt, AsyncRead, AsyncReadExt, AsyncWriteExt, BufReader};
use tokio::process::{ChildStdin, ChildStdout};
use tokio::sync::watch;

/// How many stderr lines are kept (the most recent ones).
pub const STDERR_LINES: usize = 200;
/// Longest stderr line kept, in bytes; the rest of a longer line is dropped.
const STDERR_LINE_MAX: usize = 4096;
/// After stdout closes without READY, how long to wait for the engine to exit by itself.
const EXIT_GRACE: Duration = Duration::from_secs(2);
/// How long to wait for the stderr reader to drain after the engine exited.
const STDERR_DRAIN: Duration = Duration::from_secs(1);

/// Where `SECRET {json}` lines from the engine's stdout go (a rotated ChatGPT token the shell
/// keeps in the Keychain). Never logged. Equal to any other sink, so configs still compare.
#[derive(Clone, Default)]
pub struct SecretSink(Option<SecretFn>);

type SecretFn = Arc<dyn Fn(&str) + Send + Sync>;

impl SecretSink {
    pub fn new(f: impl Fn(&str) + Send + Sync + 'static) -> Self {
        Self(Some(Arc::new(f)))
    }

    fn call(&self, json: &str) {
        if let Some(f) = &self.0 {
            f(json);
        }
    }
}

impl fmt::Debug for SecretSink {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str("SecretSink")
    }
}

impl PartialEq for SecretSink {
    fn eq(&self, _: &Self) -> bool {
        true
    }
}

impl Eq for SecretSink {}

/// How to run the engine and how long to wait at each step.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct EngineConfig {
    pub python: PathBuf,
    pub args: Vec<String>,
    /// When set, the engine gets `QUANTORA_DATA_DIR` pointing here. Otherwise it inherits
    /// whatever the shell's own environment says (e.g. `make dev` sets a dev folder).
    pub data_dir: Option<PathBuf>,
    pub ready_timeout: Duration,
    /// After the `shutdown` line, how long before SIGTERM goes to the process group.
    pub term_after: Duration,
    /// After SIGTERM, how long before SIGKILL goes to the process group.
    pub kill_after: Duration,
    /// Receives the engine's `SECRET` lines after `READY`.
    pub on_secret: SecretSink,
}

impl EngineConfig {
    /// The engine in this repository: `<repo>/engine/.venv/bin/python -m quantora_engine`,
    /// resolved at build time from `CARGO_MANIFEST_DIR` (`app/src-tauri`).
    pub fn for_repo() -> Self {
        let manifest = Path::new(env!("CARGO_MANIFEST_DIR"));
        let repo = manifest
            .ancestors()
            .nth(2)
            .expect("app/src-tauri sits two levels below the repository root");
        Self {
            python: repo.join("engine/.venv/bin/python"),
            args: vec!["-m".to_owned(), "quantora_engine".to_owned()],
            data_dir: None,
            ready_timeout: Duration::from_secs(20),
            term_after: Duration::from_secs(5),
            kill_after: Duration::from_secs(2),
            on_secret: SecretSink::default(),
        }
    }
}

/// Secrets for the engine, by name (e.g. `alpaca.key_id`). `Debug` shows the names only.
#[derive(Clone, Default, PartialEq, Eq)]
pub struct SecretMap(BTreeMap<String, String>);

impl SecretMap {
    pub fn new() -> Self {
        Self::default()
    }

    pub fn insert(&mut self, name: impl Into<String>, value: impl Into<String>) {
        self.0.insert(name.into(), value.into());
    }

    pub fn remove(&mut self, name: &str) {
        self.0.remove(name);
    }

    pub fn get(&self, name: &str) -> Option<&str> {
        self.0.get(name).map(String::as_str)
    }

    pub fn names(&self) -> impl Iterator<Item = &str> {
        self.0.keys().map(String::as_str)
    }

    pub fn is_empty(&self) -> bool {
        self.0.is_empty()
    }
}

impl fmt::Debug for SecretMap {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_set().entries(self.0.keys()).finish()
    }
}

/// The engine's own startup error: the JSON `{code, message, hint}` line it writes to
/// stderr before exiting 1.
#[derive(Debug, Clone, PartialEq, Eq, Deserialize, Serialize)]
pub struct EngineErrorLine {
    pub code: String,
    #[serde(default)]
    pub message: String,
    #[serde(default)]
    pub hint: Option<String>,
}

impl EngineErrorLine {
    /// The last stderr line that is a JSON object with a string `code`.
    fn find_last(lines: &[String]) -> Option<Self> {
        lines
            .iter()
            .rev()
            .find_map(|line| serde_json::from_str::<Self>(line.trim()).ok())
    }
}

#[derive(Debug)]
pub enum StartError {
    /// No `READY` line within `ready_timeout`; the process group was killed.
    Timeout,
    /// The engine exited before `READY`. `code` is `None` when a signal ended it.
    Exited {
        code: Option<i32>,
        error: Option<EngineErrorLine>,
    },
    /// The engine process could not be started at all.
    Spawn(io::Error),
}

impl fmt::Display for StartError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Timeout => write!(f, "The engine did not become ready in time."),
            Self::Exited { error: Some(e), .. } => write!(f, "{} ({})", e.message, e.code),
            Self::Exited { code: Some(c), .. } => write!(f, "The engine exited with code {c}."),
            Self::Exited { code: None, .. } => write!(f, "The engine was stopped by a signal."),
            Self::Spawn(e) => write!(f, "The engine could not be started: {e}"),
        }
    }
}

impl std::error::Error for StartError {
    fn source(&self) -> Option<&(dyn std::error::Error + 'static)> {
        match self {
            Self::Spawn(e) => Some(e),
            _ => None,
        }
    }
}

type StderrRing = Arc<Mutex<VecDeque<String>>>;

/// A spawned engine process, possibly still starting: enough to kill its group and wait
/// for it to be reaped. Holds no token.
#[derive(Debug, Clone)]
pub struct EngineProcess {
    pid: u32,
    exit: watch::Receiver<Option<ExitStatus>>,
}

impl EngineProcess {
    pub fn pid(&self) -> u32 {
        self.pid
    }

    /// SIGKILL the process group unless the engine was already reaped, then wait up to
    /// `limit` for it to be reaped. True once it is gone.
    pub async fn kill_and_wait(&self, limit: Duration) -> bool {
        if self.exit.borrow().is_none() {
            let _ = killpg(Pid::from_raw(self.pid as i32), Signal::SIGKILL);
        }
        let mut exit = self.exit.clone();
        matches!(
            tokio::time::timeout(limit, exit.wait_for(Option::is_some)).await,
            Ok(Ok(_)) | Ok(Err(_))
        )
    }
}

/// A running engine that has answered the handshake.
pub struct Engine {
    pid: u32,
    port: u16,
    token: String,
    stdin: tokio::sync::Mutex<Option<ChildStdin>>,
    exit: watch::Receiver<Option<ExitStatus>>,
    stderr: StderrRing,
    term_after: Duration,
    kill_after: Duration,
}

impl fmt::Debug for Engine {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_struct("Engine")
            .field("pid", &self.pid)
            .field("port", &self.port)
            .field("exit", &*self.exit.borrow())
            .finish_non_exhaustive()
    }
}

impl Engine {
    /// Spawn the engine in a new process group, send `init`, and wait for `READY port=N`.
    pub async fn start(cfg: EngineConfig, secrets: SecretMap) -> Result<Self, StartError> {
        Self::start_with(cfg, secrets, |_| {}).await
    }

    /// [`Engine::start`], calling `on_spawn` with the new process as soon as it exists (before
    /// the first await), so a caller can still wait for it to be gone if this future is
    /// dropped mid-start. Dropping the future kills the group but does not wait.
    pub async fn start_with(
        cfg: EngineConfig,
        secrets: SecretMap,
        on_spawn: impl FnOnce(EngineProcess),
    ) -> Result<Self, StartError> {
        let token = new_token();

        let mut cmd = std::process::Command::new(&cfg.python);
        cmd.args(&cfg.args)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .process_group(0);
        if let Some(dir) = &cfg.data_dir {
            cmd.env("QUANTORA_DATA_DIR", dir);
        }
        let mut child = tokio::process::Command::from(cmd)
            .spawn()
            .map_err(StartError::Spawn)?;
        let pid = child
            .id()
            .ok_or_else(|| StartError::Spawn(io::Error::other("no process id")))?;
        let mut stdin = child.stdin.take().expect("stdin is piped");
        let stdout = child.stdout.take().expect("stdout is piped");
        let stderr_pipe = child.stderr.take().expect("stderr is piped");

        let stderr: StderrRing = Arc::default();
        let stderr_task = tokio::spawn(collect_stderr(stderr_pipe, Arc::clone(&stderr)));

        // The reaper owns the child; everyone else watches for its exit status.
        let (exit_tx, exit) = watch::channel(None);
        tokio::spawn(async move {
            // `wait` only fails if the child was already reaped elsewhere, which never
            // happens here; report that as killed rather than hang the watchers.
            let status = child
                .wait()
                .await
                .unwrap_or_else(|_| ExitStatus::from_raw(Signal::SIGKILL as i32));
            let _ = exit_tx.send(Some(status));
        });

        let mut engine = Self {
            pid,
            port: 0,
            token,
            stdin: tokio::sync::Mutex::new(None),
            exit,
            stderr,
            term_after: cfg.term_after,
            kill_after: cfg.kill_after,
        };
        on_spawn(EngineProcess {
            pid,
            exit: engine.exit.clone(),
        });

        // A write error means the engine is already gone; the stdout EOF below reports it.
        let init = serde_json::json!({
            "type": "init",
            "token": engine.token,
            "secrets": secrets.0,
        });
        let _ = write_line(&mut stdin, &init).await;
        *engine.stdin.lock().await = Some(stdin);

        match tokio::time::timeout(cfg.ready_timeout, read_ready(stdout)).await {
            Ok(Some((port, stdout))) => {
                tokio::spawn(drain(stdout, cfg.on_secret.clone()));
                engine.port = port;
                Ok(engine)
            }
            Ok(None) => {
                // stdout closed without READY: the engine is exiting (or a bug closed it).
                let status = match tokio::time::timeout(EXIT_GRACE, engine.wait_exit()).await {
                    Ok(status) => {
                        engine.signal_group(Signal::SIGKILL); // anything it started before failing
                        status
                    }
                    Err(_) => engine.kill_group_and_reap().await,
                };
                let _ = tokio::time::timeout(STDERR_DRAIN, stderr_task).await;
                let error = EngineErrorLine::find_last(&engine.stderr_tail());
                Err(StartError::Exited {
                    code: status.code(),
                    error,
                })
            }
            Err(_) => {
                engine.kill_group_and_reap().await;
                Err(StartError::Timeout)
            }
        }
    }

    pub fn port(&self) -> u16 {
        self.port
    }

    /// The bearer token for the engine's HTTP API and WebSocket.
    pub fn token(&self) -> &str {
        &self.token
    }

    pub fn pid(&self) -> u32 {
        self.pid
    }

    /// The most recent stderr lines (at most [`STDERR_LINES`]), oldest first.
    pub fn stderr_tail(&self) -> Vec<String> {
        lock(&self.stderr).iter().cloned().collect()
    }

    /// Set (`Some`) or remove (`None`) a secret in the running engine.
    pub async fn send_secret(&self, name: &str, value: Option<String>) -> io::Result<()> {
        let line = serde_json::json!({ "type": "secret.update", "name": name, "value": value });
        self.send(&line).await
    }

    /// The engine's exit status, once it has exited (for any reason) and been reaped.
    pub async fn wait_exit(&self) -> ExitStatus {
        let mut exit = self.exit.clone();
        match exit.wait_for(Option::is_some).await {
            Ok(status) => status.expect("waited for Some"),
            // The reaper always sends before it ends, so this is unreachable in practice.
            Err(_) => ExitStatus::from_raw(Signal::SIGKILL as i32),
        }
    }

    /// Stop the engine: send `shutdown` and close stdin, SIGTERM the process group at
    /// `term_after` from the call, SIGKILL it `kill_after` later. Anything left in the group
    /// once the engine has exited is killed too. Returns the engine's exit status.
    ///
    /// The deadlines are fixed when the call starts and never wait on the stdin lock, so a
    /// wedged engine (not reading stdin, a `send_secret` stuck on a full pipe) is still
    /// stopped within `term_after + kill_after`.
    pub async fn shutdown(&self) -> ExitStatus {
        let term_at = tokio::time::Instant::now() + self.term_after;
        let kill_at = term_at + self.kill_after;

        let polite = async {
            if self.exited().is_none() {
                let _ = self.send(&serde_json::json!({ "type": "shutdown" })).await;
            }
            self.stdin.lock().await.take(); // EOF is a shutdown request in itself
            self.wait_exit().await
        };
        let status = match tokio::time::timeout_at(term_at, polite).await {
            Ok(status) => status,
            Err(_) => {
                self.signal_group(Signal::SIGTERM);
                match tokio::time::timeout_at(kill_at, self.wait_exit()).await {
                    Ok(status) => status,
                    Err(_) => {
                        self.signal_group(Signal::SIGKILL);
                        self.wait_exit().await
                    }
                }
            }
        };
        self.signal_group(Signal::SIGKILL); // stragglers (grandchildren) of an exited engine
        if let Ok(mut stdin) = self.stdin.try_lock() {
            stdin.take();
        }
        status
    }

    fn exited(&self) -> Option<ExitStatus> {
        *self.exit.borrow()
    }

    async fn kill_group_and_reap(&self) -> ExitStatus {
        self.signal_group(Signal::SIGKILL);
        let status = self.wait_exit().await;
        self.signal_group(Signal::SIGKILL);
        status
    }

    /// Signal the engine's process group. ESRCH (the group is already empty) is fine.
    fn signal_group(&self, signal: Signal) {
        let _ = killpg(Pid::from_raw(self.pid as i32), signal);
    }

    async fn send(&self, line: &serde_json::Value) -> io::Result<()> {
        let mut stdin = self.stdin.lock().await;
        match stdin.as_mut() {
            Some(stdin) => write_line(stdin, line).await,
            None => Err(io::Error::new(
                io::ErrorKind::BrokenPipe,
                "the engine's control channel is closed",
            )),
        }
    }
}

impl Drop for Engine {
    /// Nothing the engine started may outlive the shell: kill the whole group, whether or
    /// not the leader has exited (ESRCH on an empty group is fine).
    fn drop(&mut self) {
        self.signal_group(Signal::SIGKILL);
    }
}

/// 32 bytes of OS randomness, hex-encoded (64 characters).
fn new_token() -> String {
    let mut bytes = [0u8; 32];
    getrandom::fill(&mut bytes).expect("the OS random source is available");
    hex::encode(bytes)
}

async fn write_line(stdin: &mut ChildStdin, line: &serde_json::Value) -> io::Result<()> {
    let mut bytes = serde_json::to_vec(line).map_err(io::Error::other)?;
    bytes.push(b'\n');
    stdin.write_all(&bytes).await?;
    stdin.flush().await
}

/// Read stdout until `READY port=N`; `None` if stdout closes first.
async fn read_ready(stdout: ChildStdout) -> Option<(u16, BufReader<ChildStdout>)> {
    let mut reader = BufReader::new(stdout);
    let mut line = String::new();
    loop {
        line.clear();
        match reader.read_line(&mut line).await {
            Ok(0) | Err(_) => return None,
            Ok(_) => {
                if let Some(port) = parse_ready(&line) {
                    return Some((port, reader));
                }
            }
        }
    }
}

fn parse_ready(line: &str) -> Option<u16> {
    line.trim_end()
        .strip_prefix("READY port=")?
        .parse()
        .ok()
        .filter(|&port| port != 0)
}

/// Longest stdout line read after READY; a longer one is noise and is skipped.
const STDOUT_LINE_MAX: u64 = 64 * 1024;

/// Keep reading stdout after READY so a stray write can never block the engine. A line
/// starting `SECRET ` goes to `on_secret`; everything else is dropped.
async fn drain(mut stdout: BufReader<ChildStdout>, on_secret: SecretSink) {
    let mut line = String::new();
    loop {
        line.clear();
        let read = (&mut stdout)
            .take(STDOUT_LINE_MAX)
            .read_line(&mut line)
            .await;
        match read {
            Ok(0) | Err(_) => return,
            Ok(_) => {
                if let Some(json) = line
                    .strip_prefix("SECRET ")
                    .filter(|_| line.ends_with('\n'))
                {
                    on_secret.call(json.trim_end());
                }
            }
        }
    }
}

async fn collect_stderr(pipe: impl AsyncRead + Unpin, ring: StderrRing) {
    let mut reader = BufReader::new(pipe);
    let mut buf = Vec::new();
    loop {
        buf.clear();
        match reader.read_until(b'\n', &mut buf).await {
            Ok(0) | Err(_) => return,
            Ok(_) => {
                let end = buf.len().min(STDERR_LINE_MAX);
                let line = String::from_utf8_lossy(&buf[..end]).trim_end().to_owned();
                let mut ring = lock(&ring);
                if ring.len() == STDERR_LINES {
                    ring.pop_front();
                }
                ring.push_back(line);
            }
        }
    }
}

fn lock(ring: &StderrRing) -> std::sync::MutexGuard<'_, VecDeque<String>> {
    ring.lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ready_line_parsing() {
        assert_eq!(parse_ready("READY port=5123\n"), Some(5123));
        assert_eq!(parse_ready("READY port=0\n"), None);
        assert_eq!(parse_ready("READY port=99999\n"), None);
        assert_eq!(parse_ready("hello\n"), None);
    }

    #[test]
    fn error_line_is_the_last_json_with_a_code() {
        let lines = [
            r#"{"code":"first","message":"m"}"#.to_owned(),
            "Traceback: not json".to_owned(),
            r#"{"other":1}"#.to_owned(),
            r#"{"code":"store.locked","message":"In use.","hint":"Quit it."}"#.to_owned(),
            "trailing noise".to_owned(),
        ];
        let err = EngineErrorLine::find_last(&lines).expect("found");
        assert_eq!(err.code, "store.locked");
        assert_eq!(err.hint.as_deref(), Some("Quit it."));
        assert_eq!(EngineErrorLine::find_last(&lines[1..3]), None);
    }

    #[test]
    fn token_is_64_hex_chars() {
        let token = new_token();
        assert_eq!(token.len(), 64);
        assert!(token.chars().all(|c| c.is_ascii_hexdigit()));
        assert_ne!(token, new_token());
    }

    #[tokio::test]
    async fn stderr_ring_keeps_the_last_lines() {
        let input: String = (0..250).map(|i| format!("line {i}\n")).collect();
        let ring: StderrRing = Arc::default();
        collect_stderr(input.as_bytes(), Arc::clone(&ring)).await;
        let ring = lock(&ring);
        assert_eq!(ring.len(), STDERR_LINES);
        assert_eq!(ring.front().map(String::as_str), Some("line 50"));
        assert_eq!(ring.back().map(String::as_str), Some("line 249"));
    }
}
