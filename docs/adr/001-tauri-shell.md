# ADR 001: Tauri 2 shell with React/TS

Status: accepted

## Context
Quantora needs a smooth, beautiful desktop UI on 16 GB Apple Silicon. Charts need a web view regardless of shell.

## Decision
Use **Tauri 2** with a React 19 / TypeScript UI. The Rust side stays small: window, single instance, engine lifecycle, Keychain.

## Consequences
- The UI uses system WebKit, costing about 100-150 MB.
- Rust is required in the toolchain (rustup).
- 60 fps on WebKit must be verified in M7. If it is missed, the chart window cap drops from 20k to 10k bars first.

## Alternatives
- **Electron + React/TS:** bundles Chromium (+300-500 MB baseline), which works against the 16 GB target. Rejected.
- **Native SwiftUI:** leanest, but drops React/TS, and charts would still need a web view, giving two UI stacks. Rejected.
