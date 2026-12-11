//! The Quantora shell. `main.rs` calls [`run`]. The engine process is in [`engine`], its
//! lifecycle (restart backoff, `engine://state`) in [`supervisor`], the Alpaca key in the
//! Keychain in [`secrets`], the native window in [`window`], its navigation policy in
//! [`navigation`].

pub mod engine;
pub mod navigation;
pub mod secrets;
pub mod supervisor;
pub mod window;

use std::ffi::OsString;
use std::path::PathBuf;
use std::sync::Arc;
use std::sync::OnceLock;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Instant;

use tauri::{AppHandle, Emitter, EventTarget, Manager, RunEvent, State, Webview};

use crate::engine::{EngineConfig, SecretSink};
use crate::secrets::{KeyStatus, KeyStore, KeychainStore, OpenAiStatus};
use crate::supervisor::{EngineConnection, EngineState, Supervisor, SupervisorConfig};

/// The event carrying [`EngineState`] (never the token).
pub const STATE_EVENT: &str = "engine://state";

/// The data folder, resolved the way the engine does (`core/paths.py`): a non-empty
/// `QUANTORA_DATA_DIR` (with `~` expanded), else `~/Library/Application Support/Quantora`.
pub fn data_dir() -> PathBuf {
    resolve_data_dir(
        std::env::var_os("QUANTORA_DATA_DIR"),
        std::env::var_os("HOME"),
    )
}

fn resolve_data_dir(over: Option<OsString>, home: Option<OsString>) -> PathBuf {
    let home = PathBuf::from(home.unwrap_or_else(|| "/".into()));
    match over.filter(|dir| !dir.is_empty()) {
        Some(dir) => {
            let dir = PathBuf::from(dir);
            match dir.strip_prefix("~") {
                Ok(rest) => home.join(rest),
                Err(_) => dir,
            }
        }
        None => home.join("Library/Application Support/Quantora"),
    }
}

/// `{port, token}` for the app's own `main` webview while the engine is ready. The
/// capability grants this command to `main` only; the label check is a second fence.
#[tauri::command]
fn engine_connection(
    webview: Webview,
    supervisor: State<'_, Arc<Supervisor>>,
) -> Option<EngineConnection> {
    if webview.label() != window::MAIN {
        return None;
    }
    supervisor.connection()
}

/// The current state, for a UI that subscribes after the last `engine://state` event.
#[tauri::command]
fn engine_state(supervisor: State<'_, Arc<Supervisor>>) -> EngineState {
    supervisor.state()
}

/// "Restart engine": stop what runs, start again with a fresh attempt counter.
/// Always `Ok`: once the app is quitting the supervisor ignores restarts (it stays
/// `Stopped`), and the UI learns the outcome from `engine://state`, not from this result.
#[tauri::command]
async fn engine_restart(supervisor: State<'_, Arc<Supervisor>>) -> Result<(), String> {
    supervisor.restart().await;
    Ok(())
}

/// "Open logs": reveal `<data>/logs` in Finder.
#[tauri::command]
fn open_logs() -> Result<(), String> {
    let logs = data_dir().join("logs");
    std::fs::create_dir_all(&logs).map_err(|_| "The logs folder could not be created.")?;
    let status = std::process::Command::new("/usr/bin/open")
        .arg(&logs)
        .status()
        .map_err(|_| "Finder could not be opened.")?;
    if status.success() {
        Ok(())
    } else {
        Err("Finder could not open the logs folder.".to_owned())
    }
}

/// The app's Keychain items. Managed as state so the commands and the supervisor share it.
struct Keys(Arc<dyn KeyStore>);

/// Store the Alpaca key in the Keychain and pass it to the running engine. Returns presence
/// only; errors are plain sentences without the values.
#[tauri::command]
async fn set_alpaca_key(
    key_id: String,
    secret: String,
    key_type: String,
    keys: State<'_, Keys>,
    supervisor: State<'_, Arc<Supervisor>>,
) -> Result<KeyStatus, String> {
    secrets::set_alpaca_key(Arc::clone(&keys.0), &supervisor, key_id, secret, key_type).await
}

/// Delete the Alpaca key from the Keychain and from the running engine.
#[tauri::command]
async fn remove_alpaca_key(
    keys: State<'_, Keys>,
    supervisor: State<'_, Arc<Supervisor>>,
) -> Result<KeyStatus, String> {
    secrets::remove_alpaca_key(Arc::clone(&keys.0), &supervisor).await
}

/// Whether an Alpaca key is stored, and its type (never the key itself).
#[tauri::command]
async fn alpaca_key_status(keys: State<'_, Keys>) -> Result<KeyStatus, String> {
    secrets::alpaca_key_status(Arc::clone(&keys.0)).await
}

/// Store the OpenAI API key in the Keychain and pass it to the running engine. Presence only.
#[tauri::command]
async fn set_openai_key(
    key: String,
    keys: State<'_, Keys>,
    supervisor: State<'_, Arc<Supervisor>>,
) -> Result<OpenAiStatus, String> {
    secrets::set_openai_key(Arc::clone(&keys.0), &supervisor, key).await
}

/// Delete the OpenAI API key from the Keychain and from the running engine.
#[tauri::command]
async fn remove_openai_key(
    keys: State<'_, Keys>,
    supervisor: State<'_, Arc<Supervisor>>,
) -> Result<OpenAiStatus, String> {
    secrets::remove_openai_key(Arc::clone(&keys.0), &supervisor).await
}

/// Save an MCP bearer token for its exact endpoint. The command returns no credential.
#[tauri::command]
async fn set_mcp_token(
    id: String,
    url: String,
    token: String,
    keys: State<'_, Keys>,
    supervisor: State<'_, Arc<Supervisor>>,
) -> Result<(), String> {
    secrets::set_mcp_token(Arc::clone(&keys.0), &supervisor, id, url, token).await
}

#[tauri::command]
async fn remove_mcp_token(
    id: String,
    keys: State<'_, Keys>,
    supervisor: State<'_, Arc<Supervisor>>,
) -> Result<(), String> {
    secrets::remove_mcp_token(Arc::clone(&keys.0), &supervisor, id).await
}

/// Open ChatGPT's sign-in page in the system browser. Only `https://auth.openai.com/` pages
/// are opened, so the webview cannot use this to open anything else.
#[tauri::command]
fn open_sign_in(url: String) -> Result<(), String> {
    if !url.starts_with("https://auth.openai.com/") || url.chars().any(char::is_control) {
        return Err("That address is not opened.".to_owned());
    }
    std::process::Command::new("/usr/bin/open")
        .arg(&url)
        .spawn()
        .map(|_| ())
        .map_err(|_| "The browser could not be opened.".to_owned())
}

/// Whether an OpenAI key is stored (never the key itself).
#[tauri::command]
async fn openai_key_status(keys: State<'_, Keys>) -> Result<OpenAiStatus, String> {
    secrets::openai_key_status(Arc::clone(&keys.0)).await
}

/// When [`run`] began: the reference for launch timings.
static STARTED: OnceLock<Instant> = OnceLock::new();

const LAUNCH_MARKS: &[&str] = &["shell-visible", "engine-ready", "asset-open", "chart-ready"];

/// The stderr line for a launch milestone, or `None` for a name that is not one.
fn launch_line(mark: &str, page_ms: f64, app_ms: u128) -> Option<String> {
    if !LAUNCH_MARKS.contains(&mark) || !page_ms.is_finite() || page_ms < 0.0 {
        return None;
    }
    Some(format!(
        "quantora: launch {mark}: {page_ms:.0} ms after page start, {app_ms} ms after app start"
    ))
}

/// The UI's launch milestones (`shell/launchTiming.ts`), printed to stderr so a launch can be
/// timed without devtools. Only known milestone names are printed.
#[tauri::command]
fn launch_timing(mark: String, page_ms: f64) {
    let app_ms = STARTED.get().map_or(0, |t| t.elapsed().as_millis());
    if let Some(line) = launch_line(&mark, page_ms, app_ms) {
        eprintln!("{line}");
    }
}

/// Set once the app has begun quitting, so the engine shutdown runs exactly once before exit.
#[derive(Default)]
struct Quitting(AtomicBool);

fn new_supervisor(app: &AppHandle, keys: &Keys) -> Arc<Supervisor> {
    let handle = app.clone();
    let emit = move |state: &EngineState| {
        let _ = handle.emit_to(
            EventTarget::webview_window(window::MAIN),
            STATE_EVENT,
            state,
        );
    };
    let mut engine_cfg = EngineConfig::for_repo();
    // The engine hands over rotated ChatGPT tokens on stdout; they are kept in the Keychain.
    let token_store = Arc::clone(&keys.0);
    engine_cfg.on_secret = SecretSink::new(move |line| {
        secrets::apply_secret_line(&*token_store, line);
    });
    let cfg = SupervisorConfig::new(engine_cfg);
    // Every start reads the Keychain, so a restarted engine gets the current key.
    let source = secrets::source(Arc::clone(&keys.0));
    Arc::new(Supervisor::new(cfg, source, emit))
}

/// SIGTERM or SIGINT quits the app the normal way, so the engine is shut down first.
fn quit_on_signals(app: &AppHandle) {
    use tokio::signal::unix::{SignalKind, signal};
    for kind in [SignalKind::terminate(), SignalKind::interrupt()] {
        let app = app.clone();
        tauri::async_runtime::spawn(async move {
            let Ok(mut signals) = signal(kind) else {
                eprintln!("quantora: could not install a signal handler");
                return;
            };
            if signals.recv().await.is_some() {
                app.exit(0);
            }
        });
    }
}

fn supervisor(app: &AppHandle) -> Option<Arc<Supervisor>> {
    app.try_state::<Arc<Supervisor>>()
        .map(|state| Arc::clone(&state))
}

fn on_run_event(app: &AppHandle, event: RunEvent) {
    match event {
        RunEvent::ExitRequested { api, .. } => {
            // First request: hold the exit, stop the engine, then exit for real. Later
            // requests pass through; `Exit` below still waits for the shutdown to finish.
            if app.state::<Quitting>().0.swap(true, Ordering::SeqCst) {
                return;
            }
            if let Some(supervisor) = supervisor(app) {
                api.prevent_exit();
                let app = app.clone();
                tauri::async_runtime::spawn(async move {
                    supervisor.shutdown().await;
                    app.exit(0);
                });
            }
        }
        RunEvent::Exit => {
            // The guarantee: whatever path led here, the engine is stopped before the process
            // exits. Idempotent, and it waits for a shutdown already in progress.
            if let Some(supervisor) = supervisor(app) {
                tauri::async_runtime::block_on(supervisor.shutdown());
            }
        }
        _ => {}
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    STARTED.get_or_init(Instant::now);
    let app = tauri::Builder::default()
        // Must be registered first: a second launch hands over here and exits before
        // anything else (including the engine) starts.
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            window::focus_main(app);
        }))
        .plugin(tauri_plugin_dialog::init())
        .manage(Quitting::default())
        .setup(|app| {
            let handle = app.handle();
            window::create_main(handle)?;
            window::setup_main(handle);
            let keys = Keys(Arc::new(KeychainStore::app()));
            let supervisor = new_supervisor(handle, &keys);
            app.manage(keys);
            app.manage(Arc::clone(&supervisor));
            quit_on_signals(handle);
            tauri::async_runtime::spawn(async move { supervisor.start().await });
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            engine_connection,
            engine_state,
            engine_restart,
            open_logs,
            set_alpaca_key,
            remove_alpaca_key,
            alpaca_key_status,
            set_openai_key,
            remove_openai_key,
            set_mcp_token,
            remove_mcp_token,
            openai_key_status,
            open_sign_in,
            launch_timing
        ])
        .build(tauri::generate_context!())
        .expect("error while building Quantora");
    app.run(on_run_event);
}

#[cfg(test)]
mod tests {
    use super::*;

    fn conf() -> serde_json::Value {
        serde_json::from_str(include_str!("../tauri.conf.json")).expect("valid JSON")
    }

    #[test]
    fn launch_lines_print_known_marks_only() {
        assert_eq!(
            launch_line("shell-visible", 412.4, 903).as_deref(),
            Some("quantora: launch shell-visible: 412 ms after page start, 903 ms after app start")
        );
        assert_eq!(launch_line("token=abc", 1.0, 1), None);
        assert_eq!(launch_line("chart-ready", f64::NAN, 1), None);
        assert_eq!(launch_line("chart-ready", -1.0, 1), None);
    }

    #[test]
    fn conf_identifier_is_com_quantora_app() {
        assert_eq!(conf()["identifier"], "com.quantora.app");
    }

    #[test]
    fn main_window_is_native_overlay_with_inset_traffic_lights() {
        let window = &conf()["app"]["windows"][0];
        assert_eq!(window["label"], window::MAIN);
        // Created in code (`window::create_main`) so the navigation policy is attached.
        assert_eq!(window["create"], false);
        assert_eq!(window["width"], 1440);
        assert_eq!(window["height"], 900);
        assert_eq!(window["minWidth"], 1024);
        assert_eq!(window["minHeight"], 680);
        assert_eq!(window["hiddenTitle"], true);
        assert_eq!(window["titleBarStyle"], "Overlay");
        assert_eq!(window["decorations"], true);
        assert_eq!(window["transparent"], true);
        assert_eq!(
            window["trafficLightPosition"],
            serde_json::json!({"x": 16, "y": 24})
        );
    }

    #[test]
    fn app_commands_are_granted_to_main_only() {
        let cap: serde_json::Value =
            serde_json::from_str(include_str!("../capabilities/default.json")).expect("JSON");
        assert_eq!(cap["windows"], serde_json::json!([window::MAIN]));
        assert!(cap.get("webviews").is_none() && cap.get("remote").is_none());
        let perms: Vec<&str> = cap["permissions"]
            .as_array()
            .expect("permissions")
            .iter()
            .filter_map(|p| p.as_str())
            .collect();
        for command in [
            "allow-engine-connection",
            "allow-engine-state",
            "allow-engine-restart",
            "allow-open-logs",
            "allow-set-alpaca-key",
            "allow-remove-alpaca-key",
            "allow-alpaca-key-status",
            "allow-set-openai-key",
            "allow-remove-openai-key",
            "allow-openai-key-status",
            "allow-launch-timing",
        ] {
            assert!(perms.contains(&command), "{command} missing: {perms:?}");
        }
        // No other capability file may grant the app commands to another window.
        let others = std::fs::read_dir(concat!(env!("CARGO_MANIFEST_DIR"), "/capabilities"))
            .expect("capabilities dir")
            .count();
        assert_eq!(others, 1);
    }

    #[test]
    fn data_dir_follows_the_engine_rules() {
        let home = Some(OsString::from("/Users/me"));
        assert_eq!(
            resolve_data_dir(None, home.clone()),
            PathBuf::from("/Users/me/Library/Application Support/Quantora")
        );
        assert_eq!(
            resolve_data_dir(Some("".into()), home.clone()),
            PathBuf::from("/Users/me/Library/Application Support/Quantora")
        );
        assert_eq!(
            resolve_data_dir(Some("/tmp/q".into()), home.clone()),
            PathBuf::from("/tmp/q")
        );
        assert_eq!(
            resolve_data_dir(Some("~/dev-q".into()), home),
            PathBuf::from("/Users/me/dev-q")
        );
    }
}
