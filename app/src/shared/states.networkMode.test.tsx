// @vitest-environment jsdom
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { EngineApiError } from "../engine/errors";
import { OfflineBlocked } from "./states";

const mutate = vi.hoisted(() => vi.fn());
vi.mock("./networkMode", () => ({
  useSwitchNetworkMode: () => ({
    mutate,
    isPending: false,
    error: null,
  }),
}));

afterEach(() => {
  cleanup();
  mutate.mockReset();
});

describe("OfflineBlocked", () => {
  it("switches through the shared useSwitchNetworkMode", async () => {
    const onSwitched = vi.fn();
    render(
      <QueryClientProvider client={new QueryClient()}>
        <OfflineBlocked
          error={
            new EngineApiError(409, "network.blocked", "Blocked.", "Hint.")
          }
          onSwitched={onSwitched}
        />
      </QueryClientProvider>,
    );
    await userEvent.click(
      screen.getByRole("button", { name: "Switch to Sync mode" }),
    );
    expect(mutate).toHaveBeenCalledWith("sync", {
      onSuccess: expect.any(Function) as unknown,
    });
    const options = mutate.mock.calls[0]?.[1] as { onSuccess: () => void };
    options.onSuccess();
    expect(onSwitched).toHaveBeenCalledOnce();
  });
});
