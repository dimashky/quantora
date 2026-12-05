//! The main window's navigation policy: the webview stays on the app's own origin.
//!
//! Phase 1 is local-only, so every other navigation and every new-window request
//! (`window.open`, `target="_blank"` links such as the chart attribution logo) is refused,
//! not opened externally. Refusals are logged by scheme and host only: a full URL may carry
//! data in its path or query.

use tauri::webview::{NewWindowFeatures, NewWindowResponse};
use tauri::{Runtime, Url};

/// The bundled app's origins: `tauri://localhost` on macOS, `http://tauri.localhost` where
/// the custom protocol is served over http.
const APP_ORIGINS: &[(&str, &str, Option<u16>)] = &[
    ("tauri", "localhost", None),
    ("http", "tauri.localhost", None),
];

/// The Vite dev server (`build.devUrl`), allowed only in a dev build.
const DEV_ORIGIN: (&str, &str, Option<u16>) = ("http", "localhost", Some(1420));

/// Whether the main webview may navigate to `url`.
pub fn allow_navigation(url: &Url) -> bool {
    allow_origin(url, tauri::is_dev())
}

fn allow_origin(url: &Url, dev: bool) -> bool {
    let origin = (url.scheme(), url.host_str().unwrap_or(""), url.port());
    APP_ORIGINS.contains(&origin) || (dev && origin == DEV_ORIGIN)
}

/// Scheme and host only, never the path, query or fragment.
fn describe(url: &Url) -> String {
    match url.host_str() {
        Some(host) => format!("{}://{host}", url.scheme()),
        None => format!("{}:", url.scheme()),
    }
}

/// The `on_navigation` handler: allow the app's origin, refuse and log anything else.
pub fn on_navigation(url: &Url) -> bool {
    let allowed = allow_navigation(url);
    if !allowed {
        eprintln!("quantora: refused navigation to {}", describe(url));
    }
    allowed
}

/// The `on_new_window` handler: the app never opens a second window or an external page.
pub fn on_new_window<R: Runtime>(url: Url, _features: NewWindowFeatures) -> NewWindowResponse<R> {
    eprintln!("quantora: refused new window for {}", describe(&url));
    NewWindowResponse::Deny
}

#[cfg(test)]
mod tests {
    use super::*;

    fn url(s: &str) -> Url {
        Url::parse(s).expect("valid URL")
    }

    #[test]
    fn allow_navigation_accepts_app_origins() {
        assert!(allow_origin(&url("tauri://localhost"), false));
        assert!(allow_origin(
            &url("tauri://localhost/index.html?x=1#a"),
            false
        ));
        assert!(allow_origin(&url("http://tauri.localhost/"), false));
        assert!(allow_origin(&url("http://localhost:1420/"), true));
        // cargo test builds without the custom protocol, so this is a dev build.
        assert!(allow_navigation(&url("http://localhost:1420/src/main.tsx")));
    }

    #[test]
    fn allow_navigation_refuses_the_dev_origin_outside_dev() {
        assert!(!allow_origin(&url("http://localhost:1420/"), false));
    }

    #[test]
    fn allow_navigation_refuses_https_www_tradingview_com() {
        assert!(!allow_navigation(&url("https://www.tradingview.com/")));
    }

    #[test]
    fn allow_navigation_refuses_file_and_data() {
        assert!(!allow_navigation(&url("file:///etc/passwd")));
        assert!(!allow_navigation(&url("data:text/html,<p>hi</p>")));
    }

    #[test]
    fn allow_navigation_refuses_lookalikes() {
        for s in [
            "http://localhost:1421/",
            "http://localhost/",
            "https://localhost:1420/",
            "https://tauri.localhost/",
            "http://tauri.localhost.example.com/",
            "tauri://evil",
            "http://127.0.0.1:1420/",
            "about:blank",
        ] {
            assert!(!allow_navigation(&url(s)), "{s} allowed");
        }
    }

    #[test]
    fn allow_navigation_refuses_userinfo_and_suffix_tricks() {
        // The real host is evil.com; "tauri.localhost" is only the userinfo.
        let userinfo = url("http://tauri.localhost@evil.com/");
        assert_eq!(userinfo.host_str(), Some("evil.com"));
        assert!(!allow_navigation(&userinfo));
        // "1420.evil.com" is not a valid port, so the URL does not parse and never reaches
        // the policy (WebKit, which applies the same URL standard, cannot load it either).
        // Note: tauri-runtime-wry 2.13 lets an unparsable URL through (`unwrap_or(true)`).
        assert!(Url::parse("http://localhost:1420.evil.com/").is_err());
        assert!(!allow_navigation(&url("http://localhost:1420@evil.com/")));
        assert!(!allow_navigation(&url("http://localhost.evil.com:1420/")));
    }

    #[test]
    fn allow_navigation_refuses_ipv6_hosts() {
        for s in ["http://[::1]:1420/", "http://[::1]/", "tauri://[::1]"] {
            assert!(!allow_navigation(&url(s)), "{s} allowed");
        }
    }

    #[test]
    fn allow_navigation_refuses_an_upper_case_custom_scheme_host() {
        // The scheme is lowercased, but `tauri` is not a special scheme, so its host stays
        // as written: "LOCALHOST" is not the app's origin and is refused (fail closed).
        let upper = url("TAURI://LOCALHOST");
        assert_eq!(
            (upper.scheme(), upper.host_str()),
            ("tauri", Some("LOCALHOST"))
        );
        assert!(!allow_navigation(&upper));
        // http is special, so its host is normalised: this is the app's own origin.
        assert!(allow_navigation(&url("HTTP://TAURI.LOCALHOST/")));
        assert!(!allow_navigation(&url("HTTPS://WWW.TRADINGVIEW.COM/")));
    }

    #[test]
    fn refusals_describe_scheme_and_host_only() {
        assert_eq!(
            describe(&url("https://www.tradingview.com/x?token=abc#f")),
            "https://www.tradingview.com"
        );
        assert_eq!(describe(&url("data:text/html,secret")), "data:");
        assert_eq!(describe(&url("file:///Users/me/x")), "file:");
    }
}
