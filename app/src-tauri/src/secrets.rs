//! The Alpaca key, kept in the macOS Keychain (service [`SERVICE`]) and handed to the
//! engine on its stdin only: in `init.secrets` at every start, and as `secret.update` lines
//! when the user stores or removes it.
//!
//! Values never leave this path. The commands return presence only ([`KeyStatus`]), and
//! every error string here names what failed, never a value. Like [`crate::supervisor`],
//! this module has no Tauri types; `lib.rs` wraps it in commands.

use std::collections::BTreeMap;
use std::fmt;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex, PoisonError};

use serde::{Deserialize, Serialize};

use crate::engine::SecretMap;
use crate::supervisor::Supervisor;

/// The app's Keychain service (the bundle identifier).
pub const SERVICE: &str = "com.quantora.app";
pub const KEY_ID: &str = "alpaca.key_id";
pub const SECRET_KEY: &str = "alpaca.secret_key";
pub const KEY_TYPE: &str = "alpaca.key_type";
/// The OpenAI API key: one independent name, so it never takes part in the Alpaca key's
/// all-or-nothing rules.
pub const OPENAI_KEY: &str = "openai.api_key";
const MCP_TOKENS: &str = "mcp.tokens";
static MCP_KEYCHAIN: Mutex<()> = Mutex::new(());
/// Every name this module stores, as the engine knows them (`core/secrets.py`).
pub const NAMES: [&str; 3] = [KEY_ID, SECRET_KEY, KEY_TYPE];

/// The ChatGPT sign-in tokens the engine hands over after a sign-in or a refresh. Only these
/// names are ever accepted from the engine's `SECRET` lines.
pub const CHATGPT_NAMES: [&str; 6] = [
    "chatgpt.access_token",
    "chatgpt.refresh_token",
    "chatgpt.account_id",
    "chatgpt.expires_at",
    "chatgpt.email",
    "chatgpt.plan",
];
const CHATGPT_REFRESH: &str = "chatgpt.refresh_token";
/// The allowed values of [`KEY_TYPE`].
pub const KEY_TYPES: [&str; 2] = ["paper", "live"];

/// A Keychain failure: the operation and the name, never a value.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct KeyStoreError {
    op: &'static str,
    name: String,
}

impl KeyStoreError {
    pub fn new(op: &'static str, name: &str) -> Self {
        Self {
            op,
            name: name.to_owned(),
        }
    }
}

impl fmt::Display for KeyStoreError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "could not {} {}", self.op, self.name)
    }
}

impl std::error::Error for KeyStoreError {}

/// Where the key lives. Calls may block (a Keychain prompt), so async code runs them on
/// a blocking thread.
pub trait KeyStore: Send + Sync {
    fn get(&self, name: &str) -> Result<Option<String>, KeyStoreError>;
    fn set(&self, name: &str, value: &str) -> Result<(), KeyStoreError>;
    /// Deleting a name that is not stored is not an error.
    fn delete(&self, name: &str) -> Result<(), KeyStoreError>;
}

/// The macOS Keychain (generic passwords, account = the secret's name).
#[derive(Debug, Clone)]
pub struct KeychainStore {
    service: String,
}

impl KeychainStore {
    /// The app's own items, service [`SERVICE`].
    pub fn app() -> Self {
        Self::with_service(SERVICE)
    }

    /// Another service; tests use `com.quantora.app.test` so they never touch the app's items.
    pub fn with_service(service: &str) -> Self {
        Self {
            service: service.to_owned(),
        }
    }

    fn entry(&self, op: &'static str, name: &str) -> Result<keyring::Entry, KeyStoreError> {
        keyring::Entry::new(&self.service, name).map_err(|_| KeyStoreError::new(op, name))
    }
}

impl KeyStore for KeychainStore {
    fn get(&self, name: &str) -> Result<Option<String>, KeyStoreError> {
        match self.entry("read", name)?.get_password() {
            Ok(value) => Ok(Some(value)),
            Err(keyring::Error::NoEntry) => Ok(None),
            Err(_) => Err(KeyStoreError::new("read", name)),
        }
    }

    fn set(&self, name: &str, value: &str) -> Result<(), KeyStoreError> {
        self.entry("store", name)?
            .set_password(value)
            .map_err(|_| KeyStoreError::new("store", name))
    }

    fn delete(&self, name: &str) -> Result<(), KeyStoreError> {
        match self.entry("delete", name)?.delete_credential() {
            Ok(()) | Err(keyring::Error::NoEntry) => Ok(()),
            Err(_) => Err(KeyStoreError::new("delete", name)),
        }
    }
}

/// An in-memory store for tests. `Debug` shows the names only. It counts reads, keeps a
/// journal of write attempts (`"set <name>"`, `"delete <name>"`, never values) and can be
/// told to fail writes.
#[derive(Default)]
pub struct MemoryStore {
    values: Mutex<BTreeMap<String, String>>,
    fail_writes: AtomicBool,
    fail_on: Mutex<Option<String>>,
    fail_attempts: Mutex<Vec<usize>>,
    reads: AtomicUsize,
    journal: Mutex<Vec<String>>,
}

impl MemoryStore {
    pub fn new() -> Self {
        Self::default()
    }

    /// Make every later `set` and `delete` fail (to test error paths).
    pub fn fail_writes(&self, fail: bool) {
        self.fail_writes.store(fail, Ordering::SeqCst);
    }

    /// Make every later `set` and `delete` of `name` fail (`None`: stop failing).
    pub fn fail_on(&self, name: Option<&str>) {
        *self.fail_on.lock().unwrap_or_else(PoisonError::into_inner) = name.map(str::to_owned);
    }

    /// Make the write attempts with these journal positions (0-based, counted in
    /// [`MemoryStore::journal`]) fail.
    pub fn fail_attempts(&self, positions: &[usize]) {
        *self
            .fail_attempts
            .lock()
            .unwrap_or_else(PoisonError::into_inner) = positions.to_vec();
    }

    /// How many `get` calls were made.
    pub fn reads(&self) -> usize {
        self.reads.load(Ordering::SeqCst)
    }

    /// The write attempts so far, in order.
    pub fn journal(&self) -> Vec<String> {
        self.journal
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .clone()
    }

    pub fn clear_journal(&self) {
        self.journal
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .clear();
    }

    fn values(&self) -> std::sync::MutexGuard<'_, BTreeMap<String, String>> {
        self.values.lock().unwrap_or_else(PoisonError::into_inner)
    }

    /// Record a write attempt; `Err` when it is set to fail.
    fn write(&self, op: &'static str, name: &str) -> Result<(), KeyStoreError> {
        let position = {
            let mut journal = self.journal.lock().unwrap_or_else(PoisonError::into_inner);
            journal.push(format!("{op} {name}"));
            journal.len() - 1
        };
        let failing = self.fail_writes.load(Ordering::SeqCst)
            || self
                .fail_attempts
                .lock()
                .unwrap_or_else(PoisonError::into_inner)
                .contains(&position)
            || self
                .fail_on
                .lock()
                .unwrap_or_else(PoisonError::into_inner)
                .as_deref()
                == Some(name);
        if failing {
            Err(KeyStoreError::new(op, name))
        } else {
            Ok(())
        }
    }
}

impl fmt::Debug for MemoryStore {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.debug_set().entries(self.values().keys()).finish()
    }
}

impl KeyStore for MemoryStore {
    fn get(&self, name: &str) -> Result<Option<String>, KeyStoreError> {
        self.reads.fetch_add(1, Ordering::SeqCst);
        Ok(self.values().get(name).cloned())
    }

    fn set(&self, name: &str, value: &str) -> Result<(), KeyStoreError> {
        self.write("set", name)?;
        self.values().insert(name.to_owned(), value.to_owned());
        Ok(())
    }

    fn delete(&self, name: &str) -> Result<(), KeyStoreError> {
        self.write("delete", name)?;
        self.values().remove(name);
        Ok(())
    }
}

/// What the UI may know about the key: whether one is stored, and its type.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct KeyStatus {
    pub present: bool,
    pub key_type: Option<String>,
}

/// The engine's secrets from `store`: all three names when a complete, valid key is stored,
/// otherwise none (the engine refuses to start on a bad `alpaca.key_type`). A failed read
/// counts as no key; it is reported by name only.
pub fn load(store: &dyn KeyStore) -> SecretMap {
    let mut map = load_alpaca(store);
    if let Some(key) = load_openai(store) {
        map.insert(OPENAI_KEY, key);
    }
    if let Ok(Some(value)) = store.get(MCP_TOKENS)
        && read_mcp_credentials(&value).is_ok()
    {
        map.insert(MCP_TOKENS, value);
    }
    for (name, value) in load_chatgpt(store) {
        map.insert(name, value);
    }
    map
}

/// The stored ChatGPT session: every name that is set, but only when a refresh token exists
/// (without one there is no session). A failed read counts as signed out.
fn load_chatgpt(store: &dyn KeyStore) -> Vec<(&'static str, String)> {
    let mut found = Vec::new();
    for name in CHATGPT_NAMES {
        match store.get(name) {
            Ok(Some(value)) if !value.is_empty() => found.push((name, value)),
            Ok(_) => {}
            Err(err) => {
                eprintln!("quantora: the Keychain {err}; the engine starts signed out of ChatGPT");
                return Vec::new();
            }
        }
    }
    if found.iter().any(|(name, _)| *name == CHATGPT_REFRESH) {
        found
    } else {
        Vec::new()
    }
}

/// Apply one `SECRET` line from the engine: `{"set": {name: value}}` stores and
/// `{"remove": [name]}` deletes. Names outside [`CHATGPT_NAMES`] are ignored, values are never
/// printed, and a Keychain failure is reported by name only.
pub fn apply_secret_line(store: &dyn KeyStore, line: &str) {
    let Ok(change) = serde_json::from_str::<serde_json::Value>(line) else {
        eprintln!("quantora: ignored an unreadable secret line from the engine");
        return;
    };
    if let Some(set) = change.get("set").and_then(|v| v.as_object()) {
        for (name, value) in set {
            let Some(name) = CHATGPT_NAMES.iter().find(|n| **n == name) else {
                continue;
            };
            if let Some(value) = value.as_str().filter(|v| !v.is_empty())
                && let Err(err) = store.set(name, value)
            {
                eprintln!("quantora: the Keychain {err} (storing {name})");
            }
        }
    }
    if let Some(remove) = change.get("remove").and_then(|v| v.as_array()) {
        for name in remove.iter().filter_map(|v| v.as_str()) {
            if let Some(name) = CHATGPT_NAMES.iter().find(|n| **n == name)
                && let Err(err) = store.delete(name)
            {
                eprintln!("quantora: the Keychain {err} (removing {name})");
            }
        }
    }
}

/// The stored OpenAI key, if any. A failed read counts as no key (reported by name only).
fn load_openai(store: &dyn KeyStore) -> Option<String> {
    match store.get(OPENAI_KEY) {
        Ok(value) => value.filter(|v| !v.is_empty()),
        Err(err) => {
            eprintln!("quantora: the Keychain {err}; the engine starts without an OpenAI key");
            None
        }
    }
}

fn load_alpaca(store: &dyn KeyStore) -> SecretMap {
    let mut map = SecretMap::new();
    for name in NAMES {
        match store.get(name) {
            Ok(Some(value)) if !value.is_empty() => map.insert(name, value),
            Ok(_) => return SecretMap::new(),
            Err(err) => {
                eprintln!("quantora: the Keychain {err}; the engine starts without a key");
                return SecretMap::new();
            }
        }
    }
    if map.get(KEY_TYPE).is_some_and(|t| KEY_TYPES.contains(&t)) {
        map
    } else {
        SecretMap::new()
    }
}

/// [`load`] as the supervisor's secret source: it runs on every engine start.
pub fn source(store: Arc<dyn KeyStore>) -> impl Fn() -> SecretMap + Send + Sync + 'static {
    move || load(&*store)
}

/// Presence and type of the stored key.
pub fn status(store: &dyn KeyStore) -> KeyStatus {
    let map = load_alpaca(store);
    KeyStatus {
        present: !map.is_empty(),
        key_type: map.get(KEY_TYPE).map(str::to_owned),
    }
}

/// Validate and store the key (values are trimmed). Errors are plain sentences without
/// values.
///
/// The Keychain has no transactions, so a replace is ordered to stay safe:
/// - the old values are read first (a failed read refuses the save, nothing is written);
/// - [`KEY_TYPE`] is deleted first and written last, so a concurrent [`load`] never sees a
///   mix of old and new values as a complete key;
/// - if any write fails, the old values are written back (best effort) and the previous key
///   stays in place; with no previous key, what was written is removed.
pub fn store_key(
    store: &dyn KeyStore,
    key_id: &str,
    secret: &str,
    key_type: &str,
) -> Result<KeyStatus, String> {
    let (key_id, secret, key_type) = (key_id.trim(), secret.trim(), key_type.trim());
    if key_id.is_empty() {
        return Err("Enter the key ID.".to_owned());
    }
    if secret.is_empty() {
        return Err("Enter the secret key.".to_owned());
    }
    if !KEY_TYPES.contains(&key_type) {
        return Err("The key type must be paper or live.".to_owned());
    }
    const SAVE_FAILED: &str = "The key could not be saved in the Keychain.";
    let mut old = Vec::with_capacity(NAMES.len());
    for name in WRITE_ORDER {
        match store.get(name) {
            Ok(value) => old.push((name, value)),
            Err(err) => {
                eprintln!("quantora: the Keychain {err}; the key was not changed");
                return Err(SAVE_FAILED.to_owned());
            }
        }
    }
    // Nothing changed until `key_type` is gone; after that, `changed` lists what was written.
    let mut changed = Vec::new();
    let written = store.delete(KEY_TYPE).and_then(|()| {
        [(KEY_ID, key_id), (SECRET_KEY, secret), (KEY_TYPE, key_type)]
            .into_iter()
            .try_for_each(|(name, value)| {
                store.set(name, value)?;
                changed.push(name);
                Ok(())
            })
    });
    if let Err(err) = written {
        eprintln!("quantora: the Keychain {err}; restoring the previous key");
        restore(store, &old, &changed);
        return Err(SAVE_FAILED.to_owned());
    }
    Ok(status(store))
}

/// The order a key is written in: [`KEY_TYPE`] last, so a key is complete only once all of
/// it is stored.
const WRITE_ORDER: [&str; 3] = [KEY_ID, SECRET_KEY, KEY_TYPE];

/// The order a key is deleted in: [`KEY_TYPE`] first, so a partly deleted key is never
/// complete.
const DELETE_ORDER: [&str; 3] = [KEY_TYPE, KEY_ID, SECRET_KEY];

/// Put `old` back after a replace that failed with [`KEY_TYPE`] already deleted (it is
/// written last, so a failed replace never stored the new one). Each name in `changed` is
/// written back (or deleted if it was absent), then the old [`KEY_TYPE`] last, but only if
/// every earlier restore write succeeded: otherwise a new value could pair with an old one
/// as a complete key, so the key stays incomplete (no key) instead. Best effort; failures
/// are logged by name only.
fn restore(store: &dyn KeyStore, old: &[(&str, Option<String>)], changed: &[&str]) {
    let mut intact = true;
    for (name, value) in old.iter().filter(|(name, _)| *name != KEY_TYPE) {
        if !changed.contains(name) {
            continue; // never overwritten: the old value is still there
        }
        let result = match value {
            Some(value) => store.set(name, value),
            None => store.delete(name),
        };
        if let Err(err) = result {
            eprintln!("quantora: the Keychain {err} while restoring the previous key");
            intact = false;
        }
    }
    let old_type = old.iter().find(|(name, _)| *name == KEY_TYPE);
    match old_type {
        Some((_, Some(value))) if intact => {
            if let Err(err) = store.set(KEY_TYPE, value) {
                eprintln!("quantora: the Keychain {err} while restoring the previous key");
            }
        }
        Some((_, Some(_))) => {
            eprintln!("quantora: the previous key could not be restored; no key is stored");
        }
        _ => {}
    }
}

/// Delete all three names, [`KEY_TYPE`] first (each is tried even if one fails).
pub fn delete_key(store: &dyn KeyStore) -> Result<KeyStatus, String> {
    let mut failed = false;
    for name in DELETE_ORDER {
        if let Err(err) = store.delete(name) {
            eprintln!("quantora: the Keychain {err}");
            failed = true;
        }
    }
    if failed {
        Err("The key could not be removed from the Keychain.".to_owned())
    } else {
        Ok(status(store))
    }
}

/// Whether an OpenAI key is stored. The value never leaves this module.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct OpenAiStatus {
    pub present: bool,
}

pub fn openai_status(store: &dyn KeyStore) -> OpenAiStatus {
    OpenAiStatus {
        present: load_openai(store).is_some(),
    }
}

/// Validate and store the OpenAI key (trimmed). One name, so one write.
pub fn store_openai_key(store: &dyn KeyStore, key: &str) -> Result<OpenAiStatus, String> {
    let key = key.trim();
    if key.is_empty() {
        return Err("Enter the OpenAI API key.".to_owned());
    }
    if key.chars().any(char::is_whitespace) {
        return Err("An API key has no spaces. Check what you pasted.".to_owned());
    }
    store.set(OPENAI_KEY, key).map_err(|err| {
        eprintln!("quantora: the Keychain {err}");
        "The key could not be saved in the Keychain.".to_owned()
    })?;
    Ok(openai_status(store))
}

pub fn delete_openai_key(store: &dyn KeyStore) -> Result<OpenAiStatus, String> {
    store.delete(OPENAI_KEY).map_err(|err| {
        eprintln!("quantora: the Keychain {err}");
        "The key could not be removed from the Keychain.".to_owned()
    })?;
    Ok(openai_status(store))
}

#[derive(Deserialize, Serialize)]
struct McpCredential {
    url: String,
    token: String,
}

fn valid_mcp_id(id: &str) -> bool {
    id.len() == 36
        && id.bytes().enumerate().all(|(index, ch)| {
            if matches!(index, 8 | 13 | 18 | 23) {
                ch == b'-'
            } else {
                ch.is_ascii_digit() || matches!(ch, b'a'..=b'f')
            }
        })
}

fn valid_mcp_credential(value: &McpCredential) -> bool {
    value.url.starts_with("https://")
        && value.url.len() <= 2048
        && value.url.bytes().all(|ch| ch.is_ascii_graphic())
        && (1..=4096).contains(&value.token.len())
        && value
            .token
            .bytes()
            .all(|ch| ch.is_ascii_alphanumeric() || b"._~+/=-".contains(&ch))
}

fn read_mcp_credentials(raw: &str) -> Result<BTreeMap<String, McpCredential>, String> {
    let entries: BTreeMap<String, McpCredential> =
        serde_json::from_str(raw).map_err(|_| "The MCP credentials could not be read.")?;
    if entries.len() > 10
        || !entries
            .iter()
            .all(|(id, value)| valid_mcp_id(id) && valid_mcp_credential(value))
    {
        return Err("The MCP credentials could not be read.".to_owned());
    }
    Ok(entries)
}

fn change_mcp_token(
    store: &dyn KeyStore,
    id: String,
    credential: Option<McpCredential>,
) -> Result<(), String> {
    if !valid_mcp_id(&id)
        || credential
            .as_ref()
            .is_some_and(|value| !valid_mcp_credential(value))
    {
        return Err("Enter a valid endpoint and bearer token.".to_owned());
    }
    let _guard = MCP_KEYCHAIN.lock().unwrap_or_else(PoisonError::into_inner);
    let error = |_| "The MCP token could not be updated in the Keychain.".to_owned();
    let mut entries = match store.get(MCP_TOKENS).map_err(error)? {
        Some(raw) => read_mcp_credentials(&raw)?,
        None => BTreeMap::new(),
    };
    if let Some(value) = credential {
        entries.insert(id, value);
    } else {
        entries.remove(&id);
    }
    if entries.len() > 10 {
        return Err("Remove an unused MCP token before adding another.".to_owned());
    }
    if entries.is_empty() {
        store.delete(MCP_TOKENS).map_err(error)
    } else {
        let value = serde_json::to_string(&entries)
            .map_err(|_| "The MCP token could not be saved.".to_owned())?;
        store.set(MCP_TOKENS, &value).map_err(error)
    }
}

pub async fn set_mcp_token(
    store: Arc<dyn KeyStore>,
    supervisor: &Supervisor,
    id: String,
    url: String,
    token: String,
) -> Result<(), String> {
    blocking(store, move |store| {
        change_mcp_token(store, id, Some(McpCredential { url, token }))
    })
    .await?;
    supervisor.key_changed().await;
    Ok(())
}

pub async fn remove_mcp_token(
    store: Arc<dyn KeyStore>,
    supervisor: &Supervisor,
    id: String,
) -> Result<(), String> {
    blocking(store, move |store| change_mcp_token(store, id, None)).await?;
    supervisor.key_changed().await;
    Ok(())
}

/// Run a (possibly blocking) Keychain call off the async runtime.
async fn blocking<T: Send + 'static>(
    store: Arc<dyn KeyStore>,
    call: impl FnOnce(&dyn KeyStore) -> Result<T, String> + Send + 'static,
) -> Result<T, String> {
    tokio::task::spawn_blocking(move || call(&*store))
        .await
        .map_err(|_| "The Keychain could not be reached.".to_owned())?
}

/// The `set_alpaca_key` command: store the key in `store`, then bring the running engine up
/// to date (`secret.update` for each changed name). With no engine running, the next start
/// reads the Keychain anyway.
pub async fn set_alpaca_key(
    store: Arc<dyn KeyStore>,
    supervisor: &Supervisor,
    key_id: String,
    secret: String,
    key_type: String,
) -> Result<KeyStatus, String> {
    let result = blocking(store, move |store| {
        store_key(store, &key_id, &secret, &key_type)
    })
    .await;
    // Also after a failed write: its restore may not have brought every name back.
    supervisor.key_changed().await;
    result
}

/// The `remove_alpaca_key` command: delete the three names, then send `secret.update` with
/// `value: null` for each to the running engine.
pub async fn remove_alpaca_key(
    store: Arc<dyn KeyStore>,
    supervisor: &Supervisor,
) -> Result<KeyStatus, String> {
    let result = blocking(store, delete_key).await;
    // Even a partial delete leaves no complete key, which the engine must learn.
    supervisor.key_changed().await;
    result
}

/// The `alpaca_key_status` command.
pub async fn alpaca_key_status(store: Arc<dyn KeyStore>) -> Result<KeyStatus, String> {
    blocking(store, |store| Ok(status(store))).await
}

/// The `set_openai_key` command: store it, then bring the running engine up to date.
pub async fn set_openai_key(
    store: Arc<dyn KeyStore>,
    supervisor: &Supervisor,
    key: String,
) -> Result<OpenAiStatus, String> {
    let result = blocking(store, move |store| store_openai_key(store, &key)).await;
    supervisor.key_changed().await;
    result
}

/// The `remove_openai_key` command.
pub async fn remove_openai_key(
    store: Arc<dyn KeyStore>,
    supervisor: &Supervisor,
) -> Result<OpenAiStatus, String> {
    let result = blocking(store, delete_openai_key).await;
    supervisor.key_changed().await;
    result
}

/// The `openai_key_status` command.
pub async fn openai_key_status(store: Arc<dyn KeyStore>) -> Result<OpenAiStatus, String> {
    blocking(store, |store| Ok(openai_status(store))).await
}

#[cfg(test)]
mod tests {
    use super::*;

    const KEY: &str = "AKTESTKEYID-VALUE";
    const SECRET: &str = "SECRET-VALUE-0123456789";

    fn stored(store: &MemoryStore) -> Vec<String> {
        store.values().keys().cloned().collect()
    }

    #[test]
    fn mcp_bearer_is_loaded_only_for_stdin_and_can_be_removed() {
        let store = MemoryStore::new();
        let id = "50816f99-7216-44bc-b396-248568289aae".to_owned();
        let token = "test.mcp-token".to_owned();
        let url = "https://example.com/mcp".to_owned();
        change_mcp_token(
            &store,
            id.clone(),
            Some(McpCredential {
                url: url.clone(),
                token: token.clone(),
            }),
        )
        .expect("set");
        let loaded = load(&store);
        let parsed = read_mcp_credentials(loaded.get(MCP_TOKENS).expect("engine secret"))
            .expect("valid JSON");
        assert_eq!(parsed[&id].url, url);
        assert_eq!(parsed[&id].token, token);
        change_mcp_token(&store, id, None).expect("remove");
        assert!(load(&store).get(MCP_TOKENS).is_none());
    }

    #[test]
    fn set_then_status_reports_presence_only() {
        let store = MemoryStore::new();
        assert_eq!(
            status(&store),
            KeyStatus {
                present: false,
                key_type: None
            }
        );
        let status = store_key(&store, &format!("  {KEY}\n"), SECRET, "paper").expect("stored");
        let json = serde_json::to_value(&status).expect("serializes");
        assert_eq!(
            json,
            serde_json::json!({"present": true, "key_type": "paper"})
        );
        assert_eq!(stored(&store), [KEY_ID, KEY_TYPE, SECRET_KEY]);
        assert_eq!(store.get(KEY_ID).unwrap().as_deref(), Some(KEY), "trimmed");
        for shown in [
            json.to_string(),
            format!("{status:?}"),
            format!("{store:?}"),
        ] {
            assert!(!shown.contains(KEY) && !shown.contains(SECRET), "{shown}");
        }
        let map = load(&store);
        assert_eq!(
            map.names().collect::<Vec<_>>(),
            [KEY_ID, KEY_TYPE, SECRET_KEY]
        );
        assert!(!format!("{map:?}").contains(SECRET));
    }

    #[test]
    fn openai_key_is_independent_and_never_shown() {
        let store = MemoryStore::new();
        assert!(!openai_status(&store).present);
        assert!(store_openai_key(&store, "  sk-test key").is_err());
        assert!(store_openai_key(&store, "   ").is_err());
        let status = store_openai_key(&store, "  sk-test-VALUE\n").expect("stored");
        assert!(status.present);
        assert!(!format!("{status:?}{store:?}").contains("sk-test-VALUE"));
        // The Alpaca key is absent, the OpenAI key still reaches the engine.
        assert_eq!(load(&store).names().collect::<Vec<_>>(), [OPENAI_KEY]);
        assert!(!status_alpaca_present(&store));
        assert!(
            !openai_status(&{
                delete_openai_key(&store).expect("deleted");
                store
            })
            .present
        );
    }

    fn status_alpaca_present(store: &MemoryStore) -> bool {
        status(store).present
    }

    #[test]
    fn remove_clears_all_three() {
        let store = MemoryStore::new();
        store_key(&store, KEY, SECRET, "live").expect("stored");
        assert_eq!(status(&store).key_type.as_deref(), Some("live"));
        let status = delete_key(&store).expect("removed");
        assert_eq!(
            status,
            KeyStatus {
                present: false,
                key_type: None
            }
        );
        for name in NAMES {
            assert_eq!(store.get(name).unwrap(), None, "{name}");
        }
        assert!(load(&store).is_empty());
        // Removing again is fine.
        delete_key(&store).expect("idempotent");
    }

    #[test]
    fn invalid_key_type_rejected_without_echoing_value() {
        let store = MemoryStore::new();
        for (key_id, secret, key_type) in [
            (KEY, SECRET, "LIVE-ISH-VALUE"),
            (KEY, SECRET, ""),
            ("", SECRET, "paper"),
            ("   ", SECRET, "paper"),
            (KEY, " \t", "paper"),
        ] {
            let err = store_key(&store, key_id, secret, key_type).expect_err("rejected");
            assert!(!err.is_empty());
            for value in [KEY, SECRET, "LIVE-ISH-VALUE"] {
                assert!(!err.contains(value), "{err}");
            }
        }
        assert!(stored(&store).is_empty(), "nothing written");

        // A Keychain failure is reported without values and leaves no half key behind.
        store_key(&store, KEY, SECRET, "paper").expect("stored");
        store.fail_writes(true);
        let err = store_key(&store, "OTHER-KEY-VALUE", "OTHER-SECRET", "live").expect_err("fails");
        assert!(
            !err.contains("OTHER-KEY-VALUE") && !err.contains("OTHER-SECRET"),
            "{err}"
        );
        let err = delete_key(&store).expect_err("fails");
        assert!(!err.contains(KEY) && !err.contains(SECRET), "{err}");
    }

    #[test]
    fn load_passes_only_a_complete_valid_key() {
        let store = MemoryStore::new();
        store.set(KEY_ID, KEY).unwrap();
        store.set(SECRET_KEY, SECRET).unwrap();
        assert!(load(&store).is_empty(), "no key type");
        store.set(KEY_TYPE, "margin").unwrap();
        assert!(load(&store).is_empty(), "bad key type");
        assert!(!status(&store).present);
        store.set(KEY_TYPE, "paper").unwrap();
        assert_eq!(load(&store).get(KEY_TYPE), Some("paper"));
        assert!(status(&store).present);
    }

    fn assert_key(store: &MemoryStore, key_id: &str, secret: &str, key_type: &str) {
        let map = load(store);
        assert_eq!(map.get(KEY_ID), Some(key_id));
        assert_eq!(map.get(SECRET_KEY), Some(secret));
        assert_eq!(map.get(KEY_TYPE), Some(key_type));
    }

    #[test]
    fn failed_key_replace_keeps_the_old_key() {
        let store = MemoryStore::new();
        store_key(&store, KEY, SECRET, "paper").expect("stored");
        // Each write of the replace fails in turn; the old key survives every time.
        for name in NAMES {
            store.fail_on(Some(name));
            let err =
                store_key(&store, "NEW-KEY-VALUE", "NEW-SECRET-VALUE", "live").expect_err("fails");
            assert_eq!(err, "The key could not be saved in the Keychain.");
            store.fail_on(None);
            assert_key(&store, KEY, SECRET, "paper");
        }
        store.fail_writes(true);
        store_key(&store, "NEW-KEY-VALUE", "NEW-SECRET-VALUE", "live").expect_err("fails");
        store.fail_writes(false);
        assert_key(&store, KEY, SECRET, "paper");
        // A failed first save leaves nothing behind.
        let empty = MemoryStore::new();
        empty.fail_on(Some(KEY_TYPE));
        store_key(&empty, KEY, SECRET, "paper").expect_err("fails");
        assert!(stored(&empty).is_empty(), "{empty:?}");
    }

    #[test]
    fn a_failed_restore_never_pairs_new_and_old_values() {
        let store = MemoryStore::new();
        store_key(&store, KEY, SECRET, "paper").expect("stored");
        store.clear_journal();
        // 0 delete key_type, 1 set key_id (new), 2 set secret_key fails; then the restore:
        // 3 set key_id (old) fails. The old key_type must not come back over the new key_id
        // and the old secret.
        store.fail_attempts(&[2, 3]);
        store_key(&store, "NEW-KEY-VALUE", "NEW-SECRET-VALUE", "live").expect_err("fails");
        store.fail_attempts(&[]);
        assert_eq!(
            store.journal(),
            [
                format!("delete {KEY_TYPE}"),
                format!("set {KEY_ID}"),
                format!("set {SECRET_KEY}"),
                format!("set {KEY_ID}"),
            ]
        );
        assert!(load(&store).is_empty(), "a mixed key loads as complete");
        assert_eq!(store.get(KEY_TYPE).unwrap(), None);
    }

    #[test]
    fn key_type_is_written_last_and_deleted_first() {
        let store = MemoryStore::new();
        store_key(&store, KEY, SECRET, "paper").expect("stored");
        assert_eq!(
            store.journal(),
            [
                format!("delete {KEY_TYPE}"),
                format!("set {KEY_ID}"),
                format!("set {SECRET_KEY}"),
                format!("set {KEY_TYPE}"),
            ]
        );
        store.clear_journal();
        delete_key(&store).expect("removed");
        assert_eq!(
            store.journal().first().map(String::as_str),
            Some(format!("delete {KEY_TYPE}").as_str())
        );
        assert_eq!(store.journal().len(), 3);
    }

    #[test]
    fn store_errors_carry_no_value() {
        let err = KeyStoreError::new("store", SECRET_KEY);
        assert_eq!(err.to_string(), "could not store alpaca.secret_key");
    }

    #[test]
    fn chatgpt_lines_set_and_remove_only_known_names() {
        let store = MemoryStore::new();
        apply_secret_line(
            &store,
            r#"{"set":{"chatgpt.refresh_token":"rt-1","chatgpt.email":"a@b.test","openai.api_key":"sk-x","evil":"y"}}"#,
        );
        assert_eq!(
            stored(&store),
            vec![
                "chatgpt.email".to_owned(),
                "chatgpt.refresh_token".to_owned()
            ]
        );
        apply_secret_line(&store, r#"{"remove":["chatgpt.email","openai.api_key"]}"#);
        assert_eq!(stored(&store), vec!["chatgpt.refresh_token".to_owned()]);
        apply_secret_line(&store, "{not json");
        assert_eq!(stored(&store).len(), 1);
    }

    #[test]
    fn the_engine_gets_a_chatgpt_session_only_with_a_refresh_token() {
        let store = MemoryStore::new();
        store.set("chatgpt.email", "a@b.test").expect("set");
        assert!(load(&store).get("chatgpt.email").is_none());
        store.set("chatgpt.refresh_token", "rt-1").expect("set");
        let map = load(&store);
        assert_eq!(map.get("chatgpt.refresh_token"), Some("rt-1"));
        assert_eq!(map.get("chatgpt.email"), Some("a@b.test"));
    }
}
