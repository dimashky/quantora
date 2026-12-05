//! The native main window: a solid Deep slate background, and focusing it when a second
//! launch hands over to this instance.
//!
//! The overlay title bar, traffic-light inset (16, 24, centring them in the 40 px title row) and transparency are set in
//! `tauri.conf.json`. That entry has `create: false`: [`create_main`] builds the window from
//! it, unchanged, adding only the navigation policy ([`crate::navigation`]). The UI paints
//! every pixel opaque, the rail in Deep slate.

use tauri::window::Color;
use tauri::{AppHandle, Manager, Runtime, WebviewWindow, WebviewWindowBuilder};

use crate::navigation;

pub const MAIN: &str = "main";

/// Deep slate `#172133`: the window's background, the same navy the rail paints.
pub const DEEP_SLATE: Color = Color(0x17, 0x21, 0x33, 0xff);

/// Create the main window from its `tauri.conf.json` entry, with every option as configured,
/// and attach the navigation policy: the app's own origin only, no new windows.
pub fn create_main<R: Runtime>(app: &AppHandle<R>) -> tauri::Result<WebviewWindow<R>> {
    let config = app
        .config()
        .app
        .windows
        .iter()
        .find(|w| w.label == MAIN)
        .cloned()
        .ok_or_else(|| tauri::Error::WindowNotFound)?;
    WebviewWindowBuilder::from_config(app, &config)?
        .on_navigation(navigation::on_navigation)
        .on_new_window(navigation::on_new_window)
        .build()
}

/// Give the main window its solid Deep slate background.
pub fn setup_main<R: Runtime>(app: &AppHandle<R>) {
    let Some(window) = app.get_webview_window(MAIN) else {
        eprintln!("quantora: no main window to style");
        return;
    };
    let _ = window.set_background_color(Some(DEEP_SLATE));
}

/// Bring the main window to the front (a second launch calls this in the first instance).
pub fn focus_main<R: Runtime>(app: &AppHandle<R>) {
    if let Some(window) = app.get_webview_window(MAIN) {
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
    }
}
