// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";

import { useEngineStatus } from "../../state/engineStatus";
import { McpSources } from "./McpSources";

const { apiCall, invoke, isTauri } = vi.hoisted(() => ({
  apiCall:
    vi.fn<
      (
        method: string,
        path: string,
        options?: { body?: unknown },
      ) => Promise<unknown>
    >(),
  invoke: vi.fn<(name: string, args: unknown) => Promise<void>>(),
  isTauri: vi.fn(() => false),
}));
vi.mock("../../engine/client", () => ({ api: apiCall }));
vi.mock("@tauri-apps/api/core", () => ({ invoke, isTauri }));

const SOURCE = {
  id: "aaaaaaaa-0000-4000-8000-000000000001",
  name: "Market news",
  url: "https://markets.example/mcp",
  enabled: false,
  tools: [],
  has_token: false,
};
const NEWS = {
  name: "news",
  description: "Search market headlines.",
  input_schema: {
    type: "object",
    required: ["ticker"],
    properties: {
      ticker: { type: "string" },
      cutoff: { type: "integer" },
    },
  },
  read_only: true,
  schema_fingerprint: "test-fingerprint",
};

function mount(networkMode: "offline" | "hybrid" = "hybrid") {
  useEngineStatus.getState().applyShellState({ kind: "ready", port: 7 });
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <McpSources networkMode={networkMode} />
    </QueryClientProvider>,
  );
}

afterEach(() => {
  cleanup();
  useEngineStatus.getState().reset();
  apiCall.mockReset();
  invoke.mockReset();
  isTauri.mockReset();
  isTauri.mockReturnValue(false);
});

it("saves a disabled source without contacting the remote endpoint", async () => {
  apiCall.mockImplementation((method, _path, options) =>
    Promise.resolve(
      method === "put"
        ? {
            sources: (options?.body as { sources: object[] }).sources.map(
              (source) => ({ ...source, has_token: false }),
            ),
          }
        : { sources: [] },
    ),
  );
  mount();
  await screen.findByText("No MCP sources configured.");
  fireEvent.change(screen.getByLabelText("Source name"), {
    target: { value: SOURCE.name },
  });
  fireEvent.change(screen.getByLabelText("HTTPS endpoint"), {
    target: { value: SOURCE.url },
  });
  fireEvent.click(screen.getByRole("button", { name: "Add source" }));
  await screen.findByRole("heading", { name: SOURCE.name });
  expect(apiCall).toHaveBeenCalledWith("put", "/mcp/sources", {
    body: {
      sources: [
        {
          id: expect.any(String) as unknown,
          name: SOURCE.name,
          url: SOURCE.url,
          enabled: false,
          tools: [],
        },
      ],
    },
  });
  expect(apiCall.mock.calls.some(([, path]) => path === "/mcp/discover")).toBe(
    false,
  );
});

it("discovers tools, approves only mapped read-only tools, and then enables the source", async () => {
  apiCall.mockImplementation((method, path, options) => {
    if (path === "/mcp/discover") {
      return Promise.resolve({
        tools: [NEWS, { ...NEWS, name: "publish", read_only: false }],
      });
    }
    if (method === "put") {
      return Promise.resolve({
        sources: (options?.body as { sources: object[] }).sources.map(
          (source) => ({ ...source, has_token: false }),
        ),
      });
    }
    return Promise.resolve({ sources: [SOURCE] });
  });
  mount();
  const discover = await screen.findByRole("button", {
    name: "Discover tools",
  });
  const enabled = screen.getByRole<HTMLInputElement>("checkbox", {
    name: "Enable Market news",
  });
  expect(enabled.disabled).toBe(true);
  fireEvent.click(discover);
  const tool = await screen.findByRole("group", { name: "news" });
  const approve = within(tool).getByRole<HTMLButtonElement>("button", {
    name: "Approve tool",
  });
  expect(approve.disabled).toBe(true);
  expect(
    within(screen.getByRole("group", { name: "publish" })).queryByRole(
      "button",
    ),
  ).toBeNull();
  fireEvent.change(within(tool).getByLabelText("ticker (required)"), {
    target: { value: "symbol" },
  });
  fireEvent.change(within(tool).getByLabelText("cutoff"), {
    target: { value: "to_ms" },
  });
  fireEvent.click(approve);
  await waitFor(() => {
    expect(enabled.disabled).toBe(false);
  });
  fireEvent.click(enabled);
  await waitFor(() => {
    expect(apiCall).toHaveBeenLastCalledWith("put", "/mcp/sources", {
      body: {
        sources: [
          {
            id: SOURCE.id,
            name: SOURCE.name,
            url: SOURCE.url,
            enabled: true,
            tools: [
              {
                name: NEWS.name,
                description: NEWS.description,
                arguments: { ticker: "symbol", cutoff: "to_ms" },
                schema_fingerprint: NEWS.schema_fingerprint,
              },
            ],
          },
        ],
      },
    });
  });
});

it("blocks discovery outside Hybrid and sends the bearer token through the shell only", async () => {
  isTauri.mockReturnValue(true);
  invoke.mockResolvedValue(undefined);
  apiCall.mockResolvedValue({ sources: [SOURCE] });
  mount("offline");
  const discover = await screen.findByRole<HTMLButtonElement>("button", {
    name: "Discover tools",
  });
  expect(discover.disabled).toBe(true);
  fireEvent.change(screen.getByLabelText("Bearer token for Market news"), {
    target: { value: "private-token" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Save token" }));
  await waitFor(() => {
    expect(invoke).toHaveBeenCalledWith("set_mcp_token", {
      id: SOURCE.id,
      url: SOURCE.url,
      token: "private-token",
    });
  });
  expect(JSON.stringify(apiCall.mock.calls)).not.toContain("private-token");
  expect(
    screen.getByLabelText<HTMLInputElement>("Bearer token for Market news")
      .value,
  ).toBe("");
});

it("flags changed tool permissions and disables the source after the last approval is revoked", async () => {
  const enabled = {
    ...SOURCE,
    enabled: true,
    tools: [
      {
        name: NEWS.name,
        description: NEWS.description,
        arguments: { ticker: "symbol" },
        schema_fingerprint: NEWS.schema_fingerprint,
      },
    ],
  };
  apiCall.mockImplementation((method, path, options) => {
    if (path === "/mcp/discover") {
      return Promise.resolve({
        tools: [{ ...NEWS, schema_fingerprint: "updated-fingerprint" }],
      });
    }
    if (method === "put") {
      return Promise.resolve({
        sources: [
          {
            ...(options?.body as { sources: object[] }).sources[0],
            has_token: false,
          },
        ],
      });
    }
    return Promise.resolve({ sources: [enabled] });
  });
  mount();
  fireEvent.click(
    await screen.findByRole("button", { name: "Discover tools" }),
  );
  expect(await screen.findByText(/This tool changed/)).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Approve tool" })).toBeNull();
  fireEvent.click(
    screen.getByRole("button", { name: "Revoke approval for news" }),
  );
  await screen.findByRole("button", { name: "Approve tool" });
  const checkbox = screen.getByRole<HTMLInputElement>("checkbox", {
    name: "Enable Market news",
  });
  expect(checkbox.disabled).toBe(true);
  expect(checkbox.checked).toBe(false);
});
