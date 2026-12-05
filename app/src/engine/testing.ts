/** Test doubles shared by the engine tests: a scriptable WebSocket and a manual frame clock. */

export class MockWebSocket {
  static instances: MockWebSocket[] = [];

  onopen: ((ev: Event) => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onclose: ((ev: Pick<CloseEvent, "code">) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  readonly protocols: string[];
  closedByClient = false;

  constructor(
    readonly url: string,
    protocols?: string | string[],
  ) {
    this.protocols = protocols === undefined ? [] : [protocols].flat();
    MockWebSocket.instances.push(this);
  }

  static reset(): void {
    MockWebSocket.instances = [];
  }

  static last(): MockWebSocket {
    const ws = MockWebSocket.instances.at(-1);
    if (!ws) throw new Error("no WebSocket was opened");
    return ws;
  }

  close(): void {
    this.closedByClient = true;
  }

  open(): void {
    this.onopen?.(new Event("open"));
  }

  send(event: { type: string; data: unknown }): void {
    this.onmessage?.(
      new MessageEvent("message", { data: JSON.stringify(event) }),
    );
  }

  sendRaw(data: string): void {
    this.onmessage?.(new MessageEvent("message", { data }));
  }

  serverClose(code: number): void {
    this.onclose?.(
      Object.assign(new Event("close"), { code, reason: "", wasClean: true }),
    );
  }
}

/** A requestAnimationFrame stand-in that runs callbacks only when `flush()` is called. */
export class ManualFrames {
  private queue = new Map<number, FrameRequestCallback>();
  requested = 0;

  readonly request = (cb: FrameRequestCallback): number => {
    this.requested += 1;
    this.queue.set(this.requested, cb);
    return this.requested;
  };

  readonly cancel = (id: number): void => {
    this.queue.delete(id);
  };

  get pending(): number {
    return this.queue.size;
  }

  flush(): void {
    const due = [...this.queue.values()];
    this.queue.clear();
    for (const cb of due) cb(0);
  }
}
