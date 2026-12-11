/// The app's own commands. Listing them makes Tauri generate `allow-<command>` permissions,
/// so only windows whose capability grants them (`main`, see `capabilities/default.json`)
/// can call them; without this list every command is open to every webview.
const COMMANDS: &[&str] = &[
    "engine_connection",
    "engine_state",
    "engine_restart",
    "open_logs",
    "set_alpaca_key",
    "remove_alpaca_key",
    "alpaca_key_status",
    "set_openai_key",
    "remove_openai_key",
    "set_mcp_token",
    "remove_mcp_token",
    "openai_key_status",
    "open_sign_in",
    "launch_timing",
];

fn main() {
    tauri_build::try_build(
        tauri_build::Attributes::new()
            .app_manifest(tauri_build::AppManifest::new().commands(COMMANDS)),
    )
    .expect("tauri build script");
}
