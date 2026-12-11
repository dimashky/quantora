//! The Alpaca key path: Keychain store -> engine stdin. Most tests drive the supervisor with
//! a `MemoryStore` and `tests/fake_engine.py` in `capture:` mode, which records every
//! control line it receives. Two `#[ignore]` tests use the real Keychain (a test service,
//! never the app's own) and the real engine.

use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use serde_json::{Value, json};

use quantora_lib::engine::EngineConfig;
use quantora_lib::secrets::{
    self, KEY_ID, KEY_TYPE, KeyStatus, KeyStore, KeychainStore, MemoryStore, NAMES, SECRET_KEY,
};
use quantora_lib::supervisor::{EngineState, Supervisor, SupervisorConfig};

const KEY: &str = "TESTKEY123";
const SECRET: &str = "TESTSECRET456";

type Log = Arc<Mutex<Vec<EngineState>>>;

fn capture_config(path: &Path) -> SupervisorConfig {
    let script = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/fake_engine.py");
    SupervisorConfig {
        engine: EngineConfig {
            python: PathBuf::from("python3"),
            args: vec![
                script.to_string_lossy().into_owned(),
                format!("capture:{}", path.display()),
            ],
            data_dir: None,
            ready_timeout: Duration::from_secs(10),
            term_after: Duration::from_millis(500),
            kill_after: Duration::from_millis(500),
            on_secret: Default::default(),
        },
        backoff_unit: Duration::from_millis(20),
        stable_after: Duration::from_secs(60),
    }
}

fn supervisor(cfg: SupervisorConfig, store: &Arc<dyn KeyStore>) -> (Supervisor, Log) {
    let log: Log = Arc::default();
    let sink = Arc::clone(&log);
    let sup = Supervisor::new(
        cfg,
        secrets::source(Arc::clone(store)),
        move |s: &EngineState| {
            sink.lock().unwrap().push(s.clone());
        },
    );
    (sup, log)
}

async fn wait_ready(log: &Log, count: usize) {
    let deadline = Instant::now() + Duration::from_secs(20);
    loop {
        let states = log.lock().unwrap().clone();
        let ready = states
            .iter()
            .filter(|s| matches!(s, EngineState::Ready { .. }))
            .count();
        if ready >= count {
            return;
        }
        assert!(Instant::now() < deadline, "no Ready #{count}: {states:?}");
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
}

/// The captured `init` and `secret.update` lines, once there are at least `n`.
async fn captured(path: &Path, n: usize) -> Vec<Value> {
    let deadline = Instant::now() + Duration::from_secs(10);
    loop {
        let lines: Vec<Value> = std::fs::read_to_string(path)
            .unwrap_or_default()
            .lines()
            .map(|l| serde_json::from_str::<Value>(l).expect("JSON line"))
            .filter(|msg| msg["type"] != "shutdown")
            .collect();
        if lines.len() >= n {
            return lines;
        }
        assert!(
            Instant::now() < deadline,
            "only {} lines: {lines:?}",
            lines.len()
        );
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
}

fn update(name: &str, value: Option<&str>) -> Value {
    json!({"type": "secret.update", "name": name, "value": value})
}

fn assert_no_values(what: &str, text: &str) {
    assert!(
        !text.contains(KEY) && !text.contains(SECRET),
        "{what}: {text}"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn secret_update_lines_written() {
    let dir = tempfile::tempdir().expect("tmp");
    let capture = dir.path().join("control.jsonl");
    let store: Arc<dyn KeyStore> = Arc::new(MemoryStore::new());
    let (sup, log) = supervisor(capture_config(&capture), &store);
    sup.start().await;
    wait_ready(&log, 1).await;
    let lines = captured(&capture, 1).await;
    assert_eq!(lines[0]["type"], "init");
    assert_eq!(lines[0]["secrets"], json!({}));

    let status = secrets::set_alpaca_key(
        Arc::clone(&store),
        &sup,
        KEY.to_owned(),
        SECRET.to_owned(),
        "paper".to_owned(),
    )
    .await
    .expect("set");
    assert_eq!(
        status,
        KeyStatus {
            present: true,
            key_type: Some("paper".to_owned())
        }
    );
    // The values travel only in these stdin lines, exactly in this shape.
    let lines = captured(&capture, 4).await;
    assert_eq!(
        lines[1..],
        [
            update(KEY_ID, Some(KEY)),
            update(KEY_TYPE, Some("paper")),
            update(SECRET_KEY, Some(SECRET)),
        ]
    );

    let status = secrets::remove_alpaca_key(Arc::clone(&store), &sup)
        .await
        .expect("remove");
    assert!(!status.present && status.key_type.is_none());
    let lines = captured(&capture, 7).await;
    assert_eq!(
        lines[4..],
        [
            update(KEY_ID, None),
            update(KEY_TYPE, None),
            update(SECRET_KEY, None),
        ]
    );
    sup.shutdown().await;

    // Nothing else the shell produced carries a value: states, statuses, errors.
    for state in log.lock().unwrap().iter() {
        assert_no_values("state", &serde_json::to_string(state).unwrap());
    }
    assert_no_values("status", &serde_json::to_string(&status).unwrap());
    let err = secrets::set_alpaca_key(
        Arc::clone(&store),
        &sup,
        KEY.to_owned(),
        SECRET.to_owned(),
        "TESTKEY123-type".to_owned(),
    )
    .await
    .expect_err("bad type");
    assert_no_values("error", &err);
    assert_eq!(captured(&capture, 7).await.len(), 7, "no more lines");
}

#[tokio::test(flavor = "multi_thread")]
async fn every_start_reads_the_current_keychain() {
    let dir = tempfile::tempdir().expect("tmp");
    let capture = dir.path().join("control.jsonl");
    let store: Arc<dyn KeyStore> = Arc::new(MemoryStore::new());
    let (sup, log) = supervisor(capture_config(&capture), &store);

    // Stored before any engine runs: no update to send, the first init carries it.
    secrets::set_alpaca_key(
        Arc::clone(&store),
        &sup,
        KEY.to_owned(),
        SECRET.to_owned(),
        "live".to_owned(),
    )
    .await
    .expect("set");
    sup.start().await;
    wait_ready(&log, 1).await;
    let lines = captured(&capture, 1).await;
    assert_eq!(
        lines[0]["secrets"],
        json!({KEY_ID: KEY, KEY_TYPE: "live", SECRET_KEY: SECRET})
    );

    // Removed by hand while running (no update sent): the restart still sees the change.
    for name in NAMES {
        store.delete(name).unwrap();
    }
    sup.restart().await;
    wait_ready(&log, 2).await;
    let lines = captured(&capture, 2).await;
    assert_eq!(lines.len(), 2, "{lines:?}");
    assert_eq!(lines[1]["type"], "init");
    assert_eq!(lines[1]["secrets"], json!({}));

    // Re-storing the same key twice sends only what changed (nothing the second time).
    for _ in 0..2 {
        secrets::set_alpaca_key(
            Arc::clone(&store),
            &sup,
            KEY.to_owned(),
            SECRET.to_owned(),
            "live".to_owned(),
        )
        .await
        .expect("set");
    }
    assert_eq!(captured(&capture, 5).await.len(), 5);
    let status = secrets::alpaca_key_status(Arc::clone(&store))
        .await
        .expect("status");
    assert!(status.present);
    sup.shutdown().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn keychain_read_once_per_start_when_keys_unchanged() {
    let dir = tempfile::tempdir().expect("tmp");
    let capture = dir.path().join("control.jsonl");
    let memory = Arc::new(MemoryStore::new());
    secrets::store_key(&*memory, KEY, SECRET, "paper").expect("stored");
    let store: Arc<dyn KeyStore> = Arc::clone(&memory) as Arc<dyn KeyStore>;
    let (sup, log) = supervisor(capture_config(&capture), &store);
    // Alpaca names, the OpenAI key, the MCP credential bundle, and the ChatGPT session names.
    let one_load = NAMES.len() + 2 + quantora_lib::secrets::CHATGPT_NAMES.len();
    let before = memory.reads();

    sup.start().await;
    wait_ready(&log, 1).await;
    assert_eq!(
        memory.reads() - before,
        one_load,
        "one Keychain read per start"
    );
    sup.restart().await;
    wait_ready(&log, 2).await;
    assert_eq!(memory.reads() - before, 2 * one_load);
    let lines = captured(&capture, 2).await;
    assert_eq!(lines.len(), 2, "no updates for an unchanged key: {lines:?}");
    sup.shutdown().await;
}

#[tokio::test(flavor = "multi_thread")]
async fn key_changed_during_a_start_reaches_the_engine() {
    let dir = tempfile::tempdir().expect("tmp");
    let capture = dir.path().join("control.jsonl");
    let memory = Arc::new(MemoryStore::new());
    let store: Arc<dyn KeyStore> = Arc::clone(&memory) as Arc<dyn KeyStore>;
    let (sup, log) = supervisor(capture_config(&capture), &store);

    sup.start().await;
    // The start has read the (empty) Keychain; the engine is not ready yet.
    let deadline = Instant::now() + Duration::from_secs(10);
    while memory.reads() == 0 {
        assert!(
            Instant::now() < deadline,
            "the start never read the Keychain"
        );
        tokio::time::sleep(Duration::from_millis(1)).await;
    }
    secrets::set_alpaca_key(
        Arc::clone(&store),
        &sup,
        KEY.to_owned(),
        SECRET.to_owned(),
        "paper".to_owned(),
    )
    .await
    .expect("set");
    wait_ready(&log, 1).await;
    // Whichever side won the race, the engine ends up with the key (the fake records the
    // lines it gets asynchronously, so poll for them).
    let want = json!({KEY_ID: KEY, KEY_TYPE: "paper", SECRET_KEY: SECRET});
    let deadline = Instant::now() + Duration::from_secs(10);
    loop {
        let lines = captured(&capture, 1).await;
        let mut held: serde_json::Map<String, Value> =
            lines[0]["secrets"].as_object().cloned().unwrap_or_default();
        for line in &lines[1..] {
            held.insert(
                line["name"].as_str().expect("name").to_owned(),
                line["value"].clone(),
            );
        }
        if Value::Object(held) == want {
            break;
        }
        assert!(
            Instant::now() < deadline,
            "engine never got the key: {lines:?}"
        );
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    sup.shutdown().await;
}

/// Deletes the test service's items when dropped, so a failed assertion cleans up too.
struct TestItems(KeychainStore);

impl Drop for TestItems {
    fn drop(&mut self) {
        for name in NAMES {
            let _ = self.0.delete(name);
        }
    }
}

#[test]
#[ignore = "uses the real macOS Keychain (service com.quantora.app.test)"]
fn real_keychain_round_trip() {
    let items = TestItems(KeychainStore::with_service("com.quantora.app.test"));
    let store = &items.0;
    for name in NAMES {
        assert_eq!(store.get(name).expect("read"), None, "{name} left over");
    }
    let status = secrets::store_key(store, KEY, SECRET, "paper").expect("stored");
    assert!(status.present);
    assert_eq!(store.get(KEY_ID).expect("read").as_deref(), Some(KEY));
    assert_eq!(
        store.get(SECRET_KEY).expect("read").as_deref(),
        Some(SECRET)
    );
    assert_eq!(store.get(KEY_TYPE).expect("read").as_deref(), Some("paper"));
    assert_eq!(secrets::load(store).get(SECRET_KEY), Some(SECRET));

    let status = secrets::delete_key(store).expect("deleted");
    assert!(!status.present);
    for name in NAMES {
        assert_eq!(store.get(name).expect("read"), None, "{name} not deleted");
    }
}

fn files_under(dir: &Path, out: &mut Vec<PathBuf>) {
    for entry in std::fs::read_dir(dir).expect("readable").flatten() {
        let path = entry.path();
        if path.is_dir() {
            files_under(&path, out);
        } else {
            out.push(path);
        }
    }
}

#[tokio::test(flavor = "multi_thread")]
#[ignore = "runs the real venv engine; needs `make setup`"]
async fn real_engine_never_writes_the_key() {
    let data = tempfile::tempdir().expect("tmp");
    let mut engine = EngineConfig::for_repo();
    engine.data_dir = Some(data.path().to_path_buf());
    let store: Arc<dyn KeyStore> = Arc::new(MemoryStore::new());
    let (sup, log) = supervisor(SupervisorConfig::new(engine), &store);
    sup.start().await;
    wait_ready(&log, 1).await;

    secrets::set_alpaca_key(
        Arc::clone(&store),
        &sup,
        KEY.to_owned(),
        SECRET.to_owned(),
        "paper".to_owned(),
    )
    .await
    .expect("set");
    tokio::time::sleep(Duration::from_millis(500)).await; // let the engine log and audit it
    sup.shutdown().await;

    let mut files = Vec::new();
    files_under(data.path(), &mut files);
    let mut logged_update = false;
    for file in &files {
        let bytes = std::fs::read(file).expect("readable");
        let text = String::from_utf8_lossy(&bytes);
        assert_no_values(&file.display().to_string(), &text);
        logged_update |= text.contains("Secret alpaca.secret_key updated");
    }
    assert!(logged_update, "the engine received the update: {files:?}");
    eprintln!("checked {} files under the temp data dir", files.len());
}
