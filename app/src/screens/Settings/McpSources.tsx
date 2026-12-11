import { invoke, isTauri } from "@tauri-apps/api/core";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { type SubmitEvent, useRef, useState } from "react";

import { Button } from "../../design/primitives";
import { api, type ApiResponse } from "../../engine/client";
import { EngineApiError } from "../../engine/errors";
import { ConfirmDialog } from "../../shared/ConfirmDialog";
import { useEngineStatus } from "../../state/engineStatus";

const SOURCES_KEY = ["mcp", "sources"] as const;
const FIELD_LABEL = {
  symbol: "Public symbol",
  timeframe: "Timeframe",
  from_date: "Range start date (UTC)",
  to_date: "Range end date (UTC)",
  from_ms: "Range start (UTC milliseconds)",
  to_ms: "Range end (UTC milliseconds)",
} as const;

type ChartField = keyof typeof FIELD_LABEL;
type SourceResponse = ApiResponse<"/mcp/sources", "get">["sources"][number];
type Source = Omit<SourceResponse, "tools"> &
  Required<Pick<SourceResponse, "tools">>;
type SourceConfig = Omit<Source, "has_token">;
type Tool = ApiResponse<"/mcp/discover", "post">["tools"][number];
type Mapping = Record<string, ChartField>;

function config({ id, name, url, enabled, tools }: Source): SourceConfig {
  return { id, name, url, enabled, tools };
}

function object(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function fieldsFor(schema: unknown): ChartField[] {
  switch (object(schema).type) {
    case "string":
      return ["symbol", "timeframe", "from_date", "to_date"];
    case "integer":
    case "number":
      return ["from_ms", "to_ms"];
    default:
      return [];
  }
}

function ToolApproval({
  tool,
  busy,
  onApprove,
}: {
  tool: Tool;
  busy: boolean;
  onApprove: (mapping: Mapping) => void;
}) {
  const [mapping, setMapping] = useState<Mapping>({});
  const schema = object(tool.input_schema);
  const props = Object.entries(object(schema.properties));
  const required = Array.isArray(schema.required)
    ? schema.required.filter((x): x is string => typeof x === "string")
    : [];
  const supported = required.every((name) =>
    props.some(
      ([property, value]) => property === name && fieldsFor(value).length > 0,
    ),
  );

  return (
    <fieldset className="q-mcp-tool">
      <legend>{tool.name}</legend>
      {tool.description && <p className="q-key-note">{tool.description}</p>}
      {!tool.read_only ? (
        <p className="q-key-note">
          The server does not mark this tool read-only.
        </p>
      ) : !supported ? (
        <p className="q-key-note">
          This tool requires inputs that Quantora cannot supply.
        </p>
      ) : (
        <>
          {props.map(([name, schema]) => {
            const options = fieldsFor(schema);
            if (options.length === 0) return null;
            const needed = required.includes(name);
            return (
              <label key={name} className="q-key-field">
                <span className="q-key-label">
                  {name}
                  {needed ? " (required)" : ""}
                </span>
                <select
                  className="q-input q-select"
                  value={Object.hasOwn(mapping, name) ? mapping[name] : ""}
                  onChange={(event) => {
                    const next = options.find(
                      (option) => option === event.currentTarget.value,
                    );
                    setMapping((previous) =>
                      next === undefined
                        ? Object.fromEntries(
                            Object.entries(previous).filter(
                              ([key]) => key !== name,
                            ),
                          )
                        : { ...previous, [name]: next },
                    );
                  }}
                  disabled={busy}
                >
                  <option value="">
                    {needed ? "Choose a chart field" : "Do not send"}
                  </option>
                  {options.map((option) => (
                    <option key={option} value={option}>
                      {FIELD_LABEL[option]}
                    </option>
                  ))}
                </select>
              </label>
            );
          })}
          <div className="q-key-actions">
            <Button
              disabled={
                busy || required.some((name) => !Object.hasOwn(mapping, name))
              }
              onClick={() => {
                onApprove(mapping);
              }}
            >
              Approve tool
            </Button>
          </div>
        </>
      )}
    </fieldset>
  );
}

function SourceToken({
  source,
  busy,
  run,
  refresh,
}: {
  source: Source;
  busy: boolean;
  run: (work: () => Promise<void>) => void;
  refresh: () => Promise<void>;
}) {
  const input = useRef<HTMLInputElement>(null);
  const save = (event: SubmitEvent) => {
    event.preventDefault();
    const token = input.current?.value.trim();
    if (!input.current || !token) return;
    input.current.value = "";
    run(async () => {
      await invoke("set_mcp_token", {
        id: source.id,
        url: source.url,
        token,
      }).catch(() => {
        throw new Error("The bearer token could not be saved in the Keychain.");
      });
      await refresh();
    });
  };

  return (
    <>
      <p className="q-key-note">
        {source.has_token
          ? "Bearer token saved in the Keychain."
          : "No bearer token saved."}
      </p>
      {isTauri() && (
        <form className="q-key-form" onSubmit={save} autoComplete="off">
          <label className="q-key-field">
            <span className="q-key-label">Bearer token for {source.name}</span>
            <input
              ref={input}
              className="q-input"
              type="password"
              spellCheck={false}
              autoComplete="off"
              maxLength={4096}
              required
              disabled={busy}
            />
          </label>
          <div className="q-key-actions">
            <Button type="submit" disabled={busy}>
              Save token
            </Button>
            {source.has_token && (
              <Button
                disabled={busy}
                onClick={() => {
                  run(async () => {
                    await invoke("remove_mcp_token", { id: source.id }).catch(
                      () => {
                        throw new Error(
                          "The bearer token could not be removed from the Keychain.",
                        );
                      },
                    );
                    await refresh();
                  });
                }}
              >
                Remove token
              </Button>
            )}
          </div>
        </form>
      )}
    </>
  );
}

export function McpSources({ networkMode }: { networkMode: string }) {
  const ready = useEngineStatus((state) => state.status.kind === "ready");
  const client = useQueryClient();
  const query = useQuery({
    queryKey: SOURCES_KEY,
    queryFn: ({ signal }) => api("get", "/mcp/sources", { signal }),
    enabled: ready,
    retry: false,
  });
  const [discovered, setDiscovered] = useState<Record<string, Tool[]>>({});
  const [discovering, setDiscovering] = useState<string | null>(null);
  const [removing, setRemoving] = useState<Source | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const locked = useRef(false);
  const addName = useRef<HTMLInputElement>(null);
  const sources = (query.data?.sources ?? []).map((source) => ({
    ...source,
    tools: source.tools ?? [],
  }));
  const hybrid = networkMode === "hybrid";

  const persist = async (next: SourceConfig[]) => {
    const result = await api("put", "/mcp/sources", {
      body: { sources: next },
    });
    client.setQueryData(SOURCES_KEY, result);
  };
  const update = (source: SourceConfig) =>
    persist(
      sources.map((entry) => (entry.id === source.id ? source : config(entry))),
    );
  const refresh = () => client.invalidateQueries({ queryKey: SOURCES_KEY });
  const run = (work: () => Promise<void>) => {
    if (locked.current) return;
    locked.current = true;
    setBusy(true);
    setError("");
    void work()
      .catch((failure: unknown) => {
        setError(
          failure instanceof Error
            ? failure.message
            : "The MCP request failed.",
        );
      })
      .finally(() => {
        locked.current = false;
        setBusy(false);
      });
  };

  const add = (event: SubmitEvent) => {
    event.preventDefault();
    const form = event.currentTarget as HTMLFormElement;
    const fields = new FormData(form);
    const enteredName = fields.get("name");
    const enteredUrl = fields.get("url");
    if (typeof enteredName !== "string" || typeof enteredUrl !== "string")
      return;
    const name = enteredName.trim();
    const url = enteredUrl.trim();
    if (!name || !url) return;
    run(async () => {
      await persist([
        ...sources.map(config),
        {
          id: crypto.randomUUID(),
          name,
          url,
          enabled: false,
          tools: [],
        },
      ]);
      form.reset();
    });
  };

  return (
    <fieldset className="q-ai-group">
      <legend className="q-ai-legend">MCP research sources</legend>
      <div className="q-ai-group-body">
        <p className="q-key-note">
          Chart analysis can consult read-only tools you approve. Each tool
          receives only the chart fields you choose.
        </p>
        {!hybrid && (
          <p className="q-key-note">
            Switch to Hybrid mode to discover and use remote tools.
          </p>
        )}
        <form className="q-ai-group-body" autoComplete="off" onSubmit={add}>
          <div className="q-ai-cap-grid">
            <label className="q-key-field">
              <span className="q-key-label">Source name</span>
              <input
                ref={addName}
                className="q-input"
                name="name"
                maxLength={80}
                required
              />
            </label>
            <label className="q-key-field">
              <span className="q-key-label">HTTPS endpoint</span>
              <input
                className="q-input"
                type="url"
                name="url"
                pattern="https:.+"
                maxLength={2048}
                placeholder="Public HTTPS endpoint"
                required
              />
            </label>
          </div>
          <div className="q-key-actions">
            <Button type="submit" disabled={busy || !query.isSuccess}>
              Add source
            </Button>
          </div>
        </form>
        {query.isPending && ready && <p role="status">Loading MCP sources…</p>}
        {query.isError && <p role="alert">{query.error.message}</p>}
        {error && <p role="alert">{error}</p>}
        {query.isSuccess && sources.length === 0 && (
          <p className="q-key-note">No MCP sources configured.</p>
        )}
        {sources.map((source) => (
          <section key={source.id} className="q-mcp-source">
            <header>
              <h3>{source.name}</h3>
              <p className="q-key-note">{source.url}</p>
            </header>
            <label className="q-key-radio">
              <input
                type="checkbox"
                checked={source.enabled}
                disabled={
                  busy || (!source.enabled && source.tools.length === 0)
                }
                onChange={(event) => {
                  const enabled = event.currentTarget.checked;
                  run(() => update({ ...config(source), enabled }));
                }}
              />
              <span>Enable {source.name}</span>
            </label>
            <SourceToken
              source={source}
              busy={busy}
              run={run}
              refresh={refresh}
            />
            {source.tools.length > 0 && (
              <div className="q-ai-group-body" aria-label="Approved tools">
                {source.tools.map((tool) => (
                  <div key={tool.name} className="q-mcp-tool">
                    <strong>{tool.name}</strong>
                    {discovered[source.id]?.some(
                      (current) =>
                        current.name === tool.name &&
                        (!current.read_only ||
                          current.schema_fingerprint !==
                            tool.schema_fingerprint),
                    ) && (
                      <p className="q-key-note">
                        This tool changed. Revoke its approval to review the new
                        permissions.
                      </p>
                    )}
                    {Object.entries(tool.arguments).map(
                      ([parameter, field]) => (
                        <p key={parameter} className="q-key-note">
                          {parameter} receives {FIELD_LABEL[field]}.
                        </p>
                      ),
                    )}
                    {Object.keys(tool.arguments).length === 0 && (
                      <p className="q-key-note">Receives no chart fields.</p>
                    )}
                    <div className="q-key-actions">
                      <Button
                        disabled={busy}
                        aria-label={`Revoke approval for ${tool.name}`}
                        onClick={() => {
                          const tools = source.tools.filter(
                            (item) => item.name !== tool.name,
                          );
                          run(() =>
                            update({
                              ...config(source),
                              tools,
                              enabled: source.enabled && tools.length > 0,
                            }),
                          );
                        }}
                      >
                        Revoke approval
                      </Button>
                    </div>
                  </div>
                ))}
              </div>
            )}
            <div className="q-key-actions">
              <Button
                disabled={busy || !hybrid}
                onClick={() => {
                  run(async () => {
                    setDiscovering(source.id);
                    try {
                      const result = await api("post", "/mcp/discover", {
                        body: { id: source.id },
                      });
                      setDiscovered((all) => ({
                        ...all,
                        [source.id]: result.tools,
                      }));
                    } finally {
                      setDiscovering(null);
                    }
                  });
                }}
              >
                Discover tools
              </Button>
              <Button
                disabled={busy}
                onClick={() => {
                  setRemoving(source);
                }}
              >
                Remove source
              </Button>
            </div>
            {discovering === source.id && (
              <p role="status">Discovering tools…</p>
            )}
            {discovered[source.id]?.length === 0 && (
              <p className="q-key-note">This source returned no tools.</p>
            )}
            {discovered[source.id]
              ?.filter(
                (tool) => !source.tools.some((item) => item.name === tool.name),
              )
              .map((tool) => (
                <ToolApproval
                  key={`${tool.name}:${tool.schema_fingerprint}`}
                  tool={tool}
                  busy={busy}
                  onApprove={(args) => {
                    run(() =>
                      update({
                        ...config(source),
                        tools: [
                          ...source.tools,
                          {
                            name: tool.name,
                            description: tool.description,
                            schema_fingerprint: tool.schema_fingerprint,
                            arguments: args,
                          },
                        ],
                      }),
                    );
                  }}
                />
              ))}
          </section>
        ))}
      </div>
      <ConfirmDialog
        open={removing !== null}
        onOpenChange={(open) => {
          if (!open) setRemoving(null);
        }}
        title={`Remove ${removing?.name ?? "this source"}?`}
        body="Quantora deletes the source configuration, tool approvals, and any saved bearer token."
        confirmLabel="Remove source"
        destructive
        focusAfterConfirm={() => addName.current}
        onConfirm={async () => {
          if (removing === null) return;
          if (!isTauri() && removing.has_token) {
            throw new EngineApiError(
              409,
              "mcp.desktop_required",
              "Open the desktop app to remove this source and its Keychain token.",
              null,
            );
          }
          if (removing.has_token) {
            await invoke("remove_mcp_token", { id: removing.id });
          }
          try {
            await persist(
              sources.filter((source) => source.id !== removing.id).map(config),
            );
          } catch (failure) {
            await refresh();
            throw failure;
          }
        }}
      />
    </fieldset>
  );
}
