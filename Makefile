export PATH := /opt/homebrew/opt/rustup/bin:$(HOME)/.cargo/bin:$(PATH)

TAURI_MANIFEST := app/src-tauri/Cargo.toml
# make execs simple commands with its own startup PATH, so resolve cargo explicitly.
CARGO := $(firstword $(wildcard /opt/homebrew/opt/rustup/bin/cargo $(HOME)/.cargo/bin/cargo) cargo)

.PHONY: setup test lint typegen typegen-check bench dev dev-web seed-dev e2e app-debug

setup:
	cd engine && uv sync --frozen
	cd app && pnpm install --frozen-lockfile

test:
	cd engine && uv run pytest -q -m "not live"
	pnpm -C app test
	CARGO_TARGET_DIR=app/src-tauri/target/test $(CARGO) test --locked --manifest-path $(TAURI_MANIFEST)

lint: typegen-check
	cd engine && uv run ruff check . && uv run ruff format --check . && uv run mypy quantora_engine workers/protocol/quantora_protocol
	cd engine && uv run ruff check --config pyproject.toml ../app/scripts && uv run ruff format --check --config pyproject.toml ../app/scripts && uv run mypy ../app/scripts/*.py
	pnpm -C app lint
	$(CARGO) clippy --locked --manifest-path $(TAURI_MANIFEST) -- -D warnings

# Ruling R1: dev runs never touch the real data folder.
dev: export QUANTORA_DATA_DIR := $(CURDIR)/.dev-data-tauri
dev:
	pnpm -C app tauri dev

# The debug .app bundle (app/src-tauri/target/debug/bundle/macos/Quantora.app), signed with
# your free "Apple Development" certificate (Xcode > Settings > Accounts) when one is valid,
# so the Keychain's "Always Allow" is tied to your team ID and lasts across rebuilds. Without
# one the build is ad-hoc signed and the Keychain asks again after each rebuild. Override with
# make app-debug DEV_SIGNING_IDENTITY="<identity name or SHA-1>".
DEV_SIGNING_IDENTITY ?= $(shell security find-identity -v -p codesigning 2>/dev/null | sed -n 's/.*"\(Apple Development: [^"]*\)".*/\1/p' | head -n 1)
app-debug:
	@if [ -n "$(DEV_SIGNING_IDENTITY)" ]; then \
		echo "Signing the debug app as \"$(DEV_SIGNING_IDENTITY)\"."; \
		APPLE_SIGNING_IDENTITY="$(DEV_SIGNING_IDENTITY)" pnpm -C app tauri build --debug; \
	else \
		echo "No valid Apple Development certificate: building ad-hoc signed (see docs/KNOWN_LIMITATIONS.md)."; \
		pnpm -C app tauri build --debug; \
	fi

# The browser harness: a real engine on .dev-data (random token, no secrets) and Vite on
# http://localhost:1420. Ctrl-C stops both.
dev-web:
	node app/scripts/dev-web.mjs

# Real Binance public market data into .dev-data (runs its own engine: stop dev-web first).
seed-dev:
	node app/scripts/seed-dev-data.mjs

# Playwright smoke (Chromium) against the harness, which it starts and stops itself.
# Not part of `make test`; stop `make dev-web` first. One-time browser install: pnpm -C app exec playwright install chromium
e2e:
	pnpm -C app exec playwright test
	QUANTORA_HARNESS_DATA=onboarding pnpm -C app exec playwright test

typegen:
	cd engine && uv run python -m quantora_engine.openapi > ../app/src/engine/openapi.json
	pnpm -C app exec openapi-typescript src/engine/openapi.json -o src/engine/schema.d.ts

# Regenerates into a scratch folder (inside node_modules, so it is ignored) and diffs.
TYPEGEN_TMP := app/node_modules/.cache/typegen-check
typegen-check:
	@mkdir -p $(TYPEGEN_TMP)
	@cd engine && uv run python -m quantora_engine.openapi > ../$(TYPEGEN_TMP)/openapi.json
	@pnpm -C app exec openapi-typescript node_modules/.cache/typegen-check/openapi.json -o node_modules/.cache/typegen-check/schema.d.ts >/dev/null
	@if diff -q $(TYPEGEN_TMP)/openapi.json app/src/engine/openapi.json >/dev/null 2>&1 \
	  && diff -q $(TYPEGEN_TMP)/schema.d.ts app/src/engine/schema.d.ts >/dev/null 2>&1; then :; \
	else echo "Generated engine API types are stale. Run 'make typegen' and commit the result."; exit 1; fi

bench:
	@echo "bench: no benchmarks yet (arrive in M7)"
