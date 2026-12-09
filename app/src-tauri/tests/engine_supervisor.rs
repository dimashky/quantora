//! Engine supervisor tests. Most run `tests/fake_engine.py` under the system `python3`;
//! `real_engine_handshake` (ignored by default) runs the real venv engine on a temp data dir.
//! The lifecycle tests at the end drive [`Supervisor`] with a shortened backoff unit; no
//! Tauri runtime is involved.

use std::path::PathBuf;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use nix::errno::Errno;
use nix::sys::signal::kill;
use nix::unistd::Pid;

use quantora_lib::engine::{Engine, EngineConfig, EngineErrorLine, SecretMap, StartError};
use quantora_lib::supervisor::{EngineState, Supervisor, SupervisorConfig, backoff};

fn fake(mode: &str) -> EngineConfig {
    let script = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fake_engine.py");
    EngineConfig {
        python: PathBuf::from("python3"),
        args: vec![script.to_string_lossy().into_owned(), mode.to_owned()],
        data_dir: None,
        ready_timeout: Duration::from_secs(10),
        term_after: Duration::from_millis(500),
        kill_after: Duration::from_millis(500),
        on_secret: quantora_lib::engine::SecretSink::default(),
    }
}

/// `fake(mode)` plus a pidfile the fake fills with "<engine pid> <grandchild pid>".
fn fake_with_pidfile(mode: &str, dir: &tempfile::TempDir) -> (EngineConfig, PathBuf) {
    let pidfile = dir.path().join("pids");
    let mut cfg = fake(mode);
    cfg.args.push(pidfile.to_string_lossy().into_owned());
    (cfg, pidfile)
}

fn read_pids(pidfile: &std::path::Path) -> (i32, i32) {
    let text = std::fs::read_to_string(pidfile).expect("pidfile written");
    let mut it = text.split_whitespace().map(|p| p.parse().expect("pid"));
    (
        it.next().expect("engine pid"),
        it.next().expect("grandchild pid"),
    )
}

fn secrets() -> SecretMap {
    let mut s = SecretMap::new();
    s.insert("alpaca.key_id", "KEYID-VISIBLE-NOWHERE");
    s.insert("alpaca.secret_key", "SUPERSECRET-VALUE-123");
    s
}

/// True once `pid` no longer exists (a zombie still counts as alive, so poll a little).
async fn gone(pid: i32) -> bool {
    let deadline = Instant::now() + Duration::from_secs(3);
    loop {
        if kill(Pid::from_raw(pid), None) == Err(Errno::ESRCH) {
            return true;
        }
        if Instant::now() > deadline {
            return false;
        }
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
}

async fn stderr_line(engine: &Engine, prefix: &str) -> String {
    let deadline = Instant::now() + Duration::from_secs(5);
    loop {
        if let Some(line) = engine
            .stderr_tail()
            .into_iter()
            .find(|l| l.starts_with(prefix))
        {
            return line;
        }
        assert!(
            Instant::now() < deadline,
            "no stderr line starting with {prefix:?}"
        );
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
}

#[test]
fn defaults_match_the_shell_budget() {
    let cfg = EngineConfig::for_repo();
    assert!(
        cfg.python.ends_with("engine/.venv/bin/python"),
        "{:?}",
        cfg.python
    );
    assert_eq!(cfg.args, ["-m", "quantora_engine"]);
    assert_eq!(cfg.data_dir, None);
    assert_eq!(cfg.ready_timeout, Duration::from_secs(20));
    assert_eq!(cfg.term_after, Duration::from_secs(5));
    assert_eq!(cfg.kill_after, Duration::from_secs(2));
}

#[tokio::test]
async fn handshake_reports_port() {
    let engine = Engine::start(fake("ready"), secrets())
        .await
        .expect("starts");
    assert_eq!(engine.port(), 43210);
    assert_eq!(engine.token().len(), 64);
    assert!(engine.token().chars().all(|c| c.is_ascii_hexdigit()));
    // The fake engine saw a real init line with the token and the secret names.
    let init = stderr_line(&engine, "INIT").await;
    assert_eq!(
        init,
        "INIT token_len=64 secrets=['alpaca.key_id', 'alpaca.secret_key']"
    );
    let status = engine.shutdown().await;
    assert_eq!(status.code(), Some(0));
    assert!(engine.stderr_tail().iter().any(|l| l == "SHUTDOWN"));
}

#[tokio::test]
async fn tokens_differ_per_start() {
    let a = Engine::start(fake("ready"), SecretMap::new())
        .await
        .expect("a");
    let b = Engine::start(fake("ready"), SecretMap::new())
        .await
        .expect("b");
    assert_ne!(a.token(), b.token());
    a.shutdown().await;
    b.shutdown().await;
}

#[tokio::test]
async fn send_secret_writes_update_lines() {
    let engine = Engine::start(fake("ready"), SecretMap::new())
        .await
        .expect("starts");
    engine
        .send_secret("alpaca.key_id", Some("NEW-VALUE".to_owned()))
        .await
        .expect("sent");
    engine
        .send_secret("alpaca.secret_key", None)
        .await
        .expect("sent");
    stderr_line(&engine, "SECRET alpaca.key_id set").await;
    stderr_line(&engine, "SECRET alpaca.secret_key removed").await;
    engine.shutdown().await;
}

#[tokio::test]
async fn ready_timeout() {
    let dir = tempfile::tempdir().expect("tmp");
    let (mut cfg, pidfile) = fake_with_pidfile("never_ready", &dir);
    cfg.ready_timeout = Duration::from_millis(1500);
    let started = Instant::now();
    let err = Engine::start(cfg, SecretMap::new())
        .await
        .expect_err("times out");
    assert!(matches!(err, StartError::Timeout), "{err:?}");
    assert!(started.elapsed() < Duration::from_secs(5));
    // The whole group was killed: the engine and the grandchild it started.
    let (pid, grandchild) = read_pids(&pidfile);
    assert!(gone(pid).await, "engine {pid} still alive");
    assert!(
        gone(grandchild).await,
        "grandchild {grandchild} still alive"
    );
}

#[tokio::test]
async fn startup_failure_kills_stragglers() {
    let dir = tempfile::tempdir().expect("tmp");
    let (cfg, pidfile) = fake_with_pidfile("fail_child", &dir);
    let err = Engine::start(cfg, SecretMap::new())
        .await
        .expect_err("fails");
    match err {
        StartError::Exited { code, error } => {
            assert_eq!(code, Some(1));
            assert_eq!(error.expect("parsed").code, "store.locked");
        }
        other => panic!("unexpected {other:?}"),
    }
    let (pid, grandchild) = read_pids(&pidfile);
    assert!(gone(pid).await, "engine {pid} still alive");
    assert!(
        gone(grandchild).await,
        "grandchild {grandchild} still alive"
    );
}

#[tokio::test]
async fn shutdown_deadline_holds_when_stdin_is_wedged() {
    // ignore_term never reads stdin; a writer fills the pipe and blocks holding the
    // stdin lock. Shutdown must still SIGTERM at term_after and SIGKILL kill_after later.
    let mut cfg = fake("ignore_term");
    cfg.kill_after = Duration::from_millis(200);
    let engine = Arc::new(Engine::start(cfg, SecretMap::new()).await.expect("starts"));
    let pid = engine.pid() as i32;
    let sent = Arc::new(AtomicUsize::new(0));
    let writer = {
        let (engine, sent) = (Arc::clone(&engine), Arc::clone(&sent));
        tokio::spawn(async move {
            let big = "x".repeat(16 * 1024);
            while engine.send_secret("k", Some(big.clone())).await.is_ok() {
                sent.fetch_add(1, Ordering::SeqCst);
            }
        })
    };
    // Wait until the writer stops making progress: the pipe is full.
    let mut last = usize::MAX;
    loop {
        tokio::time::sleep(Duration::from_millis(150)).await;
        let now = sent.load(Ordering::SeqCst);
        if now == last {
            break;
        }
        last = now;
    }
    assert!(
        !writer.is_finished(),
        "writer should be blocked on a full pipe"
    );

    let started = Instant::now();
    let status = engine.shutdown().await;
    let took = started.elapsed();
    assert_eq!(
        std::os::unix::process::ExitStatusExt::signal(&status),
        Some(9)
    );
    assert!(took < Duration::from_millis(1200), "took {took:?}");
    assert!(gone(pid).await, "engine {pid} still alive");
    // With the reader dead the blocked write fails and the writer ends.
    tokio::time::timeout(Duration::from_secs(2), writer)
        .await
        .expect("writer unblocked")
        .expect("writer task");
}

#[tokio::test]
async fn startup_failure_surfaces_engine_error() {
    let err = Engine::start(fake("fail"), secrets())
        .await
        .expect_err("fails");
    match err {
        StartError::Exited { code, error } => {
            assert_eq!(code, Some(1));
            let error = error.expect("engine error line parsed");
            assert_eq!(error.code, "store.locked");
            assert_eq!(
                error.hint.as_deref(),
                Some("Quit the other copy of Quantora.")
            );
        }
        other => panic!("unexpected {other:?}"),
    }
}

#[tokio::test]
async fn spawn_error_is_reported() {
    let mut cfg = fake("ready");
    cfg.python = PathBuf::from("/nonexistent/python");
    let err = Engine::start(cfg, SecretMap::new())
        .await
        .expect_err("no such file");
    assert!(matches!(err, StartError::Spawn(_)), "{err:?}");
}

#[tokio::test]
async fn shutdown_escalates_to_kill_and_reaps_group() {
    // ignore_term: neither the shutdown line nor SIGTERM stops it; SIGKILL must.
    let engine = Engine::start(fake("ignore_term"), SecretMap::new())
        .await
        .expect("starts");
    let pid = engine.pid() as i32;
    let started = Instant::now();
    let status = engine.shutdown().await;
    let took = started.elapsed();
    assert_eq!(
        std::os::unix::process::ExitStatusExt::signal(&status),
        Some(9)
    );
    assert!(
        took >= Duration::from_millis(1000),
        "escalated too early: {took:?}"
    );
    assert!(took < Duration::from_secs(4), "took {took:?}");
    assert!(gone(pid).await, "engine {pid} still alive");

    // ignore_term_child: engine and grandchild both ignore SIGTERM; SIGKILL takes the group.
    let dir = tempfile::tempdir().expect("tmp");
    let (cfg, pidfile) = fake_with_pidfile("ignore_term_child", &dir);
    let engine = Engine::start(cfg, SecretMap::new()).await.expect("starts");
    let (pid, grandchild) = read_pids(&pidfile);
    assert_eq!(pid, engine.pid() as i32);
    assert!(!gone_now(grandchild));
    let status = engine.shutdown().await;
    assert_eq!(
        std::os::unix::process::ExitStatusExt::signal(&status),
        Some(9)
    );
    assert!(gone(pid).await, "engine {pid} still alive");
    assert!(
        gone(grandchild).await,
        "grandchild {grandchild} still alive"
    );

    // spawn_child: the engine exits cleanly but leaves a grandchild that ignores SIGTERM.
    let engine = Engine::start(fake("spawn_child"), SecretMap::new())
        .await
        .expect("starts");
    let pid = engine.pid() as i32;
    let line = stderr_line(&engine, "GRANDCHILD pid=").await;
    let grandchild: i32 = line
        .trim_start_matches("GRANDCHILD pid=")
        .parse()
        .expect("pid");
    assert!(!gone_now(grandchild));
    let status = engine.shutdown().await;
    assert_eq!(status.code(), Some(0));
    assert!(gone(pid).await, "engine {pid} still alive");
    assert!(
        gone(grandchild).await,
        "grandchild {grandchild} still alive"
    );
}

fn gone_now(pid: i32) -> bool {
    kill(Pid::from_raw(pid), None) == Err(Errno::ESRCH)
}

#[tokio::test]
async fn wait_exit_reports_a_crash() {
    let engine = Engine::start(fake("crash_after:0.3"), SecretMap::new())
        .await
        .expect("starts");
    let status = tokio::time::timeout(Duration::from_secs(5), engine.wait_exit())
        .await
        .expect("exits on its own");
    assert_eq!(status.code(), Some(3));
    // Shutdown after a crash returns the same status at once.
    assert_eq!(engine.shutdown().await.code(), Some(3));
}

#[tokio::test]
async fn dropping_the_engine_kills_its_group() {
    let engine = Engine::start(fake("ignore_term"), SecretMap::new())
        .await
        .expect("starts");
    let pid = engine.pid() as i32;
    drop(engine);
    assert!(gone(pid).await, "engine {pid} still alive after drop");
}

#[test]
fn secrets_absent_from_debug() {
    let s = secrets();
    let shown = format!("{s:?} {s:#?}");
    assert!(shown.contains("alpaca.key_id"), "{shown}");
    assert!(!shown.contains("SUPERSECRET"), "{shown}");
    assert!(!shown.contains("KEYID-VISIBLE"), "{shown}");
}

#[tokio::test]
async fn engine_debug_hides_token() {
    let engine = Engine::start(fake("ready"), secrets())
        .await
        .expect("starts");
    let shown = format!("{engine:?}");
    assert!(!shown.contains(engine.token()), "{shown}");
    assert!(shown.contains("43210"), "{shown}");
    engine.shutdown().await;
}

#[tokio::test]
#[ignore = "runs the real venv engine; needs `make setup`"]
async fn real_engine_handshake() {
    let data = tempfile::tempdir().expect("tmp");
    let mut cfg = EngineConfig::for_repo();
    cfg.data_dir = Some(data.path().to_path_buf());
    let started = Instant::now();
    let engine = Engine::start(cfg, SecretMap::new())
        .await
        .expect("real engine starts");
    eprintln!(
        "real engine READY on port {} after {:?}",
        engine.port(),
        started.elapsed()
    );
    assert!(engine.port() > 0);
    let pid = engine.pid() as i32;
    let stopping = Instant::now();
    let status = engine.shutdown().await;
    let took = stopping.elapsed();
    eprintln!("real engine shut down in {took:?} with {status:?}");
    assert_eq!(status.code(), Some(0));
    assert!(took < Duration::from_secs(5), "shutdown took {took:?}");
    assert!(gone(pid).await);
    assert!(
        data.path().join("logs").is_dir(),
        "engine used the temp data dir"
    );
}

// ---- Supervisor: crash restart, backoff, engine_restart, shutdown, state events ----

fn config(mode: &str) -> SupervisorConfig {
    SupervisorConfig {
        engine: fake(mode),
        backoff_unit: Duration::from_millis(20),
        stable_after: Duration::from_secs(60),
    }
}

type Log = Arc<Mutex<Vec<EngineState>>>;

fn supervisor(cfg: SupervisorConfig) -> (Supervisor, Log) {
    let log: Log = Arc::default();
    let sink = Arc::clone(&log);
    let sup = Supervisor::new(cfg, SecretMap::new, move |state: &EngineState| {
        sink.lock().unwrap().push(state.clone());
    });
    (sup, log)
}

fn snapshot(log: &Log) -> Vec<EngineState> {
    log.lock().unwrap().clone()
}

/// Wait until the emitted states satisfy `done`.
async fn wait_for(
    log: &Log,
    what: &str,
    done: impl Fn(&[EngineState]) -> bool,
) -> Vec<EngineState> {
    let deadline = Instant::now() + Duration::from_secs(20);
    loop {
        let states = snapshot(log);
        if done(&states) {
            return states;
        }
        assert!(
            Instant::now() < deadline,
            "timed out waiting for {what}: {states:?}"
        );
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
}

fn count(states: &[EngineState], pred: impl Fn(&EngineState) -> bool) -> usize {
    states.iter().filter(|s| pred(s)).count()
}

fn is_ready(s: &EngineState) -> bool {
    matches!(s, EngineState::Ready { .. })
}

fn is_failed(s: &EngineState) -> bool {
    matches!(s, EngineState::Failed { .. })
}

#[test]
fn backoff_schedule() {
    let unit = Duration::from_secs(1);
    let schedule: Vec<_> = (1..=6).map(|attempt| backoff(attempt, unit)).collect();
    let s = Duration::from_secs;
    assert_eq!(
        schedule,
        [Some(s(1)), Some(s(2)), Some(s(4)), Some(s(8)), None, None]
    );
    assert_eq!(backoff(0, unit), None);
    assert_eq!(SupervisorConfig::new(fake("ready")).backoff_unit, unit);
}

#[tokio::test(flavor = "multi_thread")]
async fn restart_after_crash() {
    let (sup, log) = supervisor(config("crash_after:1"));
    sup.start().await;
    wait_for(&log, "first Ready", |s| s.iter().any(is_ready)).await;
    let first = sup.connection().expect("connection while ready");
    let first_pid = sup.engine_pid().expect("pid while ready") as i32;

    let states = wait_for(&log, "Ready after a restart", |s| count(s, is_ready) >= 2).await;
    let restarting = states
        .iter()
        .position(|s| matches!(s, EngineState::Restarting { .. }))
        .expect("a Restarting state");
    assert_eq!(
        states[restarting],
        EngineState::Restarting {
            attempt: 1,
            in_ms: 20
        }
    );
    assert_eq!(states[restarting + 1], EngineState::Starting);
    assert!(is_ready(&states[restarting + 2]), "{states:?}");
    assert!(
        gone(first_pid).await,
        "crashed engine {first_pid} still around"
    );

    let second = sup.connection().expect("connection after restart");
    assert_ne!(
        first.token, second.token,
        "a restarted engine gets a new token"
    );

    let pid = sup.engine_pid().expect("pid") as i32;
    sup.shutdown().await;
    assert!(gone(pid).await, "engine {pid} still alive after shutdown");
}

#[tokio::test(flavor = "multi_thread")]
async fn gives_up_after_five_tries() {
    let (sup, log) = supervisor(config("crash_after:0"));
    sup.start().await;
    let states = wait_for(&log, "Failed", |s| s.iter().any(is_failed)).await;
    // Give a (wrong) sixth start a moment to show up before counting.
    tokio::time::sleep(Duration::from_millis(200)).await;
    let states_after = snapshot(&log);
    assert_eq!(states_after.len(), states.len(), "{states_after:?}");

    assert_eq!(count(&states, |s| *s == EngineState::Starting), 5);
    let attempts: Vec<_> = states
        .iter()
        .filter_map(|s| match s {
            EngineState::Restarting { attempt, in_ms } => Some((*attempt, *in_ms)),
            _ => None,
        })
        .collect();
    assert_eq!(attempts, [(1, 20), (2, 40), (3, 80), (4, 160)]);
    match states.last() {
        Some(EngineState::Failed { error: Some(error) }) => {
            assert_eq!(error.code, "shell.engine_crashed");
            assert!(!error.message.is_empty());
        }
        other => panic!("unexpected final state {other:?}"),
    }
    assert!(sup.connection().is_none());
    assert!(is_failed(&sup.state()));
    sup.shutdown().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn final_engine_refusal_fails_without_retry() {
    // A refusal no retry can fix (here store.migration_failed) is final at once.
    let (sup, log) = supervisor(config("fail_final"));
    sup.start().await;
    let states = wait_for(&log, "Failed", |s| s.iter().any(is_failed)).await;
    assert_eq!(states.first(), Some(&EngineState::Starting));
    assert_eq!(count(&states, |s| *s == EngineState::Starting), 1);
    match states.last() {
        Some(EngineState::Failed { error: Some(error) }) => {
            assert_eq!(error.code, "store.migration_failed");
            assert_eq!(
                error.hint.as_deref(),
                Some("Quit the other copy of Quantora.")
            );
        }
        other => panic!("unexpected final state {other:?}"),
    }
    sup.shutdown().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn store_locked_is_retried_until_ready() {
    // A previous engine may still be inside its shutdown budget: store.locked is transient.
    let dir = tempfile::tempdir().expect("tmp");
    let marker = dir.path().join("locked-once");
    let (sup, log) = supervisor(config(&format!("locked_once:{}", marker.display())));
    sup.start().await;
    let states = wait_for(&log, "Ready", |s| s.iter().any(is_ready)).await;
    assert_eq!(
        states,
        [
            EngineState::Starting,
            EngineState::Restarting {
                attempt: 1,
                in_ms: 20
            },
            EngineState::Starting,
            EngineState::Ready { port: 43210 },
        ]
    );
    sup.shutdown().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn persistent_store_locked_fails_with_its_error() {
    let (sup, log) = supervisor(config("fail"));
    sup.start().await;
    let states = wait_for(&log, "Failed", |s| s.iter().any(is_failed)).await;
    assert_eq!(count(&states, |s| *s == EngineState::Starting), 5);
    match states.last() {
        Some(EngineState::Failed { error: Some(error) }) => assert_eq!(error.code, "store.locked"),
        other => panic!("unexpected final state {other:?}"),
    }
    sup.shutdown().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn restart_waits_for_a_starting_engine_to_be_gone() {
    // never_ready: the engine (and a grandchild) never answers. restart() aborts the start
    // mid-way; the old process must be dead before restart() returns, so the next engine
    // never meets its database locks.
    let dir = tempfile::tempdir().expect("tmp");
    let (engine, pidfile) = fake_with_pidfile("never_ready", &dir);
    let mut cfg = config("never_ready");
    cfg.engine = engine;
    let (sup, log) = supervisor(cfg);
    sup.start().await;
    wait_for(&log, "Starting", |s| s.contains(&EngineState::Starting)).await;
    let deadline = Instant::now() + Duration::from_secs(10);
    while !pidfile.exists()
        || std::fs::read_to_string(&pidfile)
            .unwrap_or_default()
            .is_empty()
    {
        assert!(Instant::now() < deadline, "pidfile never written");
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    let (pid, grandchild) = read_pids(&pidfile);
    std::fs::remove_file(&pidfile).expect("rm pidfile");

    sup.restart().await;
    assert!(
        gone_now(pid),
        "starting engine {pid} still alive after restart()"
    );
    assert!(
        gone(grandchild).await,
        "grandchild {grandchild} still alive"
    );

    // The same holds for shutdown() during a start.
    let deadline = Instant::now() + Duration::from_secs(10);
    while !pidfile.exists()
        || std::fs::read_to_string(&pidfile)
            .unwrap_or_default()
            .is_empty()
    {
        assert!(Instant::now() < deadline, "second pidfile never written");
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    let (pid, grandchild) = read_pids(&pidfile);
    sup.shutdown().await;
    assert!(
        gone_now(pid),
        "starting engine {pid} still alive after shutdown()"
    );
    assert!(
        gone(grandchild).await,
        "grandchild {grandchild} still alive"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn restart_resets_the_attempt_counter() {
    let (sup, log) = supervisor(config("crash_after:0.3"));
    sup.start().await;
    wait_for(&log, "Failed", |s| s.iter().any(is_failed)).await;
    let before = snapshot(&log).len();

    sup.restart().await;
    let states = wait_for(&log, "Ready after engine_restart", |s| {
        s[before..].iter().any(is_ready)
    })
    .await;
    assert_eq!(states[before], EngineState::Starting);
    // A fresh run counts from attempt 1 again.
    let states = wait_for(&log, "Restarting after engine_restart", |s| {
        s[before..]
            .iter()
            .any(|s| matches!(s, EngineState::Restarting { .. }))
    })
    .await;
    let first_retry = states[before..]
        .iter()
        .find(|s| matches!(s, EngineState::Restarting { .. }))
        .cloned();
    assert_eq!(
        first_retry,
        Some(EngineState::Restarting {
            attempt: 1,
            in_ms: 20
        })
    );
    sup.shutdown().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn restart_replaces_a_running_engine() {
    let (sup, log) = supervisor(config("ready"));
    sup.start().await;
    wait_for(&log, "Ready", |s| s.iter().any(is_ready)).await;
    let old_pid = sup.engine_pid().expect("pid") as i32;
    let old = sup.connection().expect("connection");

    sup.restart().await;
    wait_for(&log, "second Ready", |s| count(s, is_ready) >= 2).await;
    assert!(gone(old_pid).await, "old engine {old_pid} still alive");
    assert_ne!(sup.connection().expect("connection").token, old.token);
    sup.shutdown().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn shutdown_stops_the_engine_and_stays_stopped() {
    let (sup, log) = supervisor(config("ready"));
    assert!(sup.connection().is_none(), "no connection before start");
    sup.start().await;
    wait_for(&log, "Ready", |s| s.iter().any(is_ready)).await;
    let pid = sup.engine_pid().expect("pid") as i32;

    let started = Instant::now();
    sup.shutdown().await;
    assert!(started.elapsed() < Duration::from_secs(7));
    assert!(gone(pid).await, "engine {pid} still alive");
    assert_eq!(sup.state(), EngineState::Stopped);
    assert_eq!(snapshot(&log).last(), Some(&EngineState::Stopped));
    assert!(sup.connection().is_none());
    assert!(sup.engine_pid().is_none());

    // After shutdown nothing starts again, and a second shutdown is harmless.
    let len = snapshot(&log).len();
    sup.restart().await;
    sup.start().await;
    sup.shutdown().await;
    tokio::time::sleep(Duration::from_millis(200)).await;
    assert_eq!(snapshot(&log).len(), len, "{:?}", snapshot(&log));
}

#[tokio::test(flavor = "multi_thread")]
async fn shutdown_during_backoff_cancels_the_restart() {
    let mut cfg = config("crash_after:0.2");
    cfg.backoff_unit = Duration::from_secs(5);
    let (sup, log) = supervisor(cfg);
    sup.start().await;
    wait_for(&log, "Restarting", |s| {
        s.iter()
            .any(|s| matches!(s, EngineState::Restarting { .. }))
    })
    .await;
    let started = Instant::now();
    sup.shutdown().await;
    assert!(
        started.elapsed() < Duration::from_secs(1),
        "{:?}",
        started.elapsed()
    );
    assert_eq!(sup.state(), EngineState::Stopped);
}

#[tokio::test(flavor = "multi_thread")]
async fn no_token_in_state_event() {
    let (sup, log) = supervisor(config("ready"));
    sup.start().await;
    wait_for(&log, "Ready", |s| s.iter().any(is_ready)).await;
    let conn = sup.connection().expect("connection");
    assert_eq!(conn.port, 43210);
    assert_eq!(conn.token.len(), 64);
    assert!(
        !format!("{conn:?}").contains(&conn.token),
        "Debug shows the token"
    );

    let error = EngineErrorLine {
        code: "store.locked".to_owned(),
        message: "In use.".to_owned(),
        hint: Some("Quit it.".to_owned()),
    };
    let mut every = vec![
        EngineState::Starting,
        EngineState::Ready { port: conn.port },
        EngineState::Restarting {
            attempt: 2,
            in_ms: 2000,
        },
        EngineState::Failed { error: None },
        EngineState::Failed { error: Some(error) },
        EngineState::Stopped,
        sup.state(),
    ];
    every.extend(snapshot(&log));
    for state in &every {
        let json = serde_json::to_string(state).expect("serializes");
        assert!(!json.contains(&conn.token), "token in {json}");
        assert!(
            !json.to_lowercase().contains("token"),
            "token field in {json}"
        );
    }
    assert_eq!(
        serde_json::to_value(EngineState::Ready { port: 43210 }).unwrap(),
        serde_json::json!({"state": "ready", "port": 43210})
    );
    assert_eq!(
        serde_json::to_value(EngineState::Restarting {
            attempt: 1,
            in_ms: 1000
        })
        .unwrap(),
        serde_json::json!({"state": "restarting", "attempt": 1, "in_ms": 1000})
    );
    assert_eq!(
        serde_json::to_value(EngineState::Failed { error: None }).unwrap(),
        serde_json::json!({"state": "failed", "error": null})
    );
    assert_eq!(
        serde_json::to_value(EngineState::Stopped).unwrap(),
        serde_json::json!({"state": "stopped"})
    );
    sup.shutdown().await;
}

/// `ignore_term`: the engine ignores the shutdown line and SIGTERM, so every stop takes the
/// full `term_after + kill_after` (here 1.5 s, the app's 7 s scaled down).
fn slow_stop_config() -> SupervisorConfig {
    let mut cfg = config("ignore_term");
    cfg.engine.term_after = Duration::from_millis(1000);
    cfg.engine.kill_after = Duration::from_millis(500);
    cfg
}

#[tokio::test(flavor = "multi_thread")]
async fn restart_from_ready_emits_starting_before_stopping_and_clears_the_connection() {
    let (sup, log) = supervisor(slow_stop_config());
    let sup = Arc::new(sup);
    sup.start().await;
    wait_for(&log, "Ready", |s| s.iter().any(is_ready)).await;
    let old_pid = sup.engine_pid().expect("pid") as i32;
    let before = snapshot(&log).len();

    let restarting = {
        let sup = Arc::clone(&sup);
        tokio::spawn(async move { sup.restart().await })
    };
    // Well inside the old engine's 1.5 s stop: the UI already sees Starting, and the old
    // port and token are no longer handed out.
    wait_for(&log, "Starting after restart()", |s| s.len() > before).await;
    tokio::time::sleep(Duration::from_millis(100)).await;
    assert!(!gone_now(old_pid), "the old engine is still stopping");
    assert_eq!(snapshot(&log)[before..], [EngineState::Starting]);
    assert_eq!(sup.state(), EngineState::Starting);
    assert!(sup.connection().is_none(), "old connection handed out");

    restarting.await.expect("restart");
    let states = wait_for(&log, "second Ready", |s| count(s, is_ready) >= 2).await;
    // One Starting for the restart, not two.
    assert_eq!(count(&states[before..], |s| *s == EngineState::Starting), 1);
    assert!(gone(old_pid).await, "old engine {old_pid} still alive");
    assert!(sup.connection().is_some());
    sup.shutdown().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn shutdown_during_restart_finishes_within_the_deadline_and_leaves_no_engine() {
    let cfg = slow_stop_config();
    let deadline = cfg.engine.term_after + cfg.engine.kill_after; // the app's 7 s
    let log: Log = Arc::default();
    let sink = Arc::clone(&log);
    let reads = Arc::new(AtomicUsize::new(0));
    let counted = Arc::clone(&reads);
    let sup = Arc::new(Supervisor::new(
        cfg,
        move || {
            counted.fetch_add(1, Ordering::SeqCst);
            SecretMap::new()
        },
        move |state: &EngineState| sink.lock().unwrap().push(state.clone()),
    ));
    sup.start().await;
    wait_for(&log, "Ready", |s| s.iter().any(is_ready)).await;
    let old_pid = sup.engine_pid().expect("pid") as i32;
    let before = snapshot(&log).len();

    let restarting = {
        let sup = Arc::clone(&sup);
        tokio::spawn(async move { sup.restart().await })
    };
    let started = Instant::now();
    // The restart is under way (it emits Starting before it begins the old engine's stop).
    wait_for(&log, "Starting after restart()", |s| s.len() > before).await;
    sup.shutdown().await;
    // From the restart: the old engine's stop is all a quit waits for. Two stops (the old
    // engine's, then a new one's) would take 2 x deadline; allow half a deadline of slack
    // for a loaded machine and still prove the bound.
    let took = started.elapsed();
    assert!(took < deadline * 3 / 2, "quit took {took:?}");
    restarting.await.expect("restart");

    assert!(gone_now(old_pid), "old engine {old_pid} still alive");
    assert!(sup.engine_pid().is_none(), "an engine is running");
    assert_eq!(reads.load(Ordering::SeqCst), 1, "a new engine was started");
    assert_eq!(sup.state(), EngineState::Stopped);
    tokio::time::sleep(Duration::from_millis(300)).await;
    let states = snapshot(&log);
    assert_eq!(
        states[before..],
        [EngineState::Starting, EngineState::Stopped],
        "{states:?}"
    );
}

/// `SECRET` lines after READY reach the sink; other stdout lines do not.
#[tokio::test]
async fn secret_lines_reach_the_sink_after_ready() {
    let seen = Arc::new(Mutex::new(Vec::<String>::new()));
    let sink_seen = Arc::clone(&seen);
    let mut cfg = fake("secret_lines");
    cfg.on_secret = quantora_lib::engine::SecretSink::new(move |line| {
        sink_seen.lock().expect("lock").push(line.to_owned());
    });
    let engine = Engine::start(cfg, secrets()).await.expect("starts");
    let deadline = Instant::now() + Duration::from_secs(3);
    while seen.lock().expect("lock").len() < 2 && Instant::now() < deadline {
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    let lines = seen.lock().expect("lock").clone();
    assert_eq!(
        lines,
        vec![
            r#"{"set":{"chatgpt.refresh_token":"rt-1","evil.name":"x"}}"#.to_owned(),
            r#"{"remove":["chatgpt.email"]}"#.to_owned(),
        ]
    );
    engine.shutdown().await;
}
