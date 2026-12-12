/**
 * The chart assistant: chat about the open chart. Each turn can change the chart (indicators,
 * layers, panels, timeframe) and draw on it; every change is listed with Undo. A forecast is
 * only ever started by the owner's click.
 */

import { Plus, Trash2 } from "lucide-react";
import "../../../shared/chat/chat.css";
import "./assistant.css";

import { useEffect, useLayoutEffect, useRef, useState } from "react";

import { Button } from "../../../design/primitives";
import { api } from "../../../engine/client";
import type { Timeframe } from "../../../engine/bars";
import { Composer } from "../../../shared/chat/Composer";
import { Working } from "../../../shared/chat/Working";
import { useChartColors } from "../../../shared/chartColors";
import { useUi } from "../../../state/ui";
import { useLlmStatus } from "../../Research/research";
import { type Drawing, drawingColor } from "../drawings";
import type { Sessions } from "../data";
import { formatBarTime } from "../format";
import { ComparisonCard } from "./ComparisonCard";
import { AnalysisCard } from "./AnalysisCard";
import {
  analysisScope,
  type RetestSetup,
  useAnalysisActions,
  useChartAnalysis,
} from "./analysis";
import type { Layout } from "../layout";
import {
  type Applied,
  type Batch,
  type EngineAction,
  type Pending,
  applyActions,
} from "./actions";
import { COPY } from "./copy";
import {
  type ChatOut,
  type AssistantMode,
  type ViewState,
  useAssistantApi,
  useDrawings,
} from "./useAssistant";

export interface AssistantPanelProps {
  instrumentId: number | undefined;
  symbol: string | undefined;
  tf: Timeframe;
  source: string | undefined;
  /** `<tf>:<source>` of the open dataset. */
  datasetKey: string | null;
  layout: Layout;
  onShowInsights?: () => () => void;
  plottedSetup?: RetestSetup | undefined;
  onPlotSetup?: (setup: RetestSetup | null) => void;
  forecastOn?: boolean;
  setForecast?: (on: boolean) => boolean;
  sessions?: Sessions;
  precision?: number;
  overlayHidden?: boolean;
  onToggleOverlay?: () => void;
  /** The first and last bar of the window on the chart (UTC ms). */
  range: { from: number; to: number } | null;
  /** Called after the owner starts a forecast, so the overlay can be switched on. */
  onForecastStarted?: () => void;
}

interface Turn {
  id: number;
  question: string;
  reply?: string;
  resultId?: number | null | undefined;
  draft?: ChatOut["analysis"];
  comparison?: ChatOut["comparison"];
  range?: AssistantPanelProps["range"];
  error?: string;
  evidence?: ChatOut["evidence"];
  rejected?: { type: string; reason: string }[];
  fellBack?: string | null;
  applied?: (Applied & { undone: boolean })[];
  pending?: (Pending & { state: "ask" | "started" | "failed" })[];
  batch?: Batch;
}

function setupFollowUp(comparison: ChatOut["comparison"]): string | undefined {
  if (comparison?.mode !== "setup_comparison") return undefined;
  return comparison.scenarios.length
    ? "What weakens these setups?"
    : "Which confirmed levels were missing for a setup?";
}

export function AssistantPanel(props: AssistantPanelProps) {
  const { instrumentId, tf, source, datasetKey, layout } = props;
  const llm = useLlmStatus();
  const palette = useChartColors();
  const apiHooks = useAssistantApi();
  const drawings = useDrawings(instrumentId, tf);
  const sessions = props.sessions ?? "all";
  const scope = analysisScope(instrumentId, tf, source, sessions);
  const snapshot = useChartAnalysis(scope).data;
  const analysis = useAnalysisActions();
  const [analysisError, setAnalysisError] = useState<string | null>(null);
  const [undoing, setUndoing] = useState(false);
  const [applyingAnalysis, setApplyingAnalysis] = useState(false);
  const request = useRef<AbortController | null>(null);
  const activeRange = useRef(props.range);
  useLayoutEffect(() => {
    activeRange.current = props.range;
  }, [props.range]);
  useLayoutEffect(
    () => () => request.current?.abort(),
    [instrumentId, tf, source, sessions],
  );
  const pin = useUi((s) => s.assetPin);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [question, setQuestion] = useState("");
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [confirm, setConfirm] = useState<{
    sessionId: string;
    question: string;
    analyze: boolean;
    mode?: AssistantMode | undefined;
    resultId?: number | undefined;
    view: ViewState;
    preview: { role: string; content: string }[];
  } | null>(null);
  const [busy, setBusy] = useState(false);
  const threadRef = useRef<HTMLDivElement>(null);
  const nextId = useRef(1);

  useEffect(() => {
    const el = threadRef.current;
    if (!el) return;
    // The CSS gives the thread smooth scrolling (and none under reduced motion).
    el.scrollTop = el.scrollHeight;
  }, [turns, confirm, busy]);

  const view = (): ViewState | null => {
    if (instrumentId === undefined) return null;
    const on = (keys: readonly string[]) =>
      datasetKey !== null && keys.includes(datasetKey);
    return {
      instrument_id: instrumentId,
      tf,
      sessions,
      adjust: "split",
      ...(source ? { source } : {}),
      ...(props.range
        ? { visible_from_ms: props.range.from, visible_to_ms: props.range.to }
        : {}),
      indicators: layout.indicators.map((i) => ({
        id: i.id,
        params: i.params,
      })),
      structure: on(layout.structure),
      patterns: on(layout.patterns),
      forecast: props.forecastOn ?? false,
      panel: null,
      pin: pin ?? null,
    };
  };

  const env = () =>
    instrumentId === undefined || datasetKey === null
      ? null
      : {
          instrumentId,
          datasetKey,
          tf,
          setForecast: props.setForecast,
          onShowInsights: props.onShowInsights,
          deleteDrawing: apiHooks.deleteDrawing,
          restoreDrawing: apiHooks.restoreDrawing,
        };

  const patch = (id: number, change: Partial<Record<keyof Turn, unknown>>) => {
    setTurns((all) =>
      all.map((t) => (t.id === id ? ({ ...t, ...change } as Turn) : t)),
    );
  };

  const runTurn = async (
    sid: string,
    text: string,
    id: number,
    analyze: boolean,
    controller: AbortController,
    v: ViewState,
    mode?: AssistantMode,
    resultId?: number,
  ) => {
    const e = env();
    if (!e) {
      setBusy(false);
      return;
    }
    setBusy(true);
    try {
      const out = await apiHooks.chat.mutateAsync({
        sessionId: sid,
        question: text,
        view: v,
        analyze,
        mode,
        resultId,
        signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      const batch = applyActions(out.actions as EngineAction[], e);
      patch(id, {
        reply: out.analysis || out.comparison ? undefined : out.reply,
        draft: out.analysis,
        comparison: out.comparison,
        resultId: out.result_id,
        range:
          v.visible_from_ms !== undefined &&
          v.visible_from_ms !== null &&
          v.visible_to_ms !== undefined &&
          v.visible_to_ms !== null
            ? { from: v.visible_from_ms, to: v.visible_to_ms }
            : null,
        evidence: out.evidence,
        rejected: out.rejected,
        fellBack: out.fell_back_from,
        applied: batch.applied.map((a) => ({ ...a, undone: false })),
        pending: batch.pending.map((p) => ({ ...p, state: "ask" as const })),
        batch,
      });
      const ui = useUi.getState();
      if (!analyze && !mode && v.pin && ui.assetPin === v.pin)
        ui.setAssetPin(null);
    } catch (err) {
      if (controller.signal.aborted) return;
      patch(id, {
        error:
          err instanceof Error
            ? err.message
            : "The assistant could not answer.",
      });
    } finally {
      if (request.current === controller) setBusy(false);
    }
  };

  const send = async (
    override?: string,
    analyze = false,
    mode?: AssistantMode,
    resultId?: number,
  ) => {
    const text = (override ?? question).trim();
    const v = view();
    if (
      text === "" ||
      busy ||
      confirm ||
      !v ||
      blocked !== null ||
      ((analyze || mode) && !props.range)
    )
      return;
    const controller = new AbortController();
    request.current = controller;
    setAnalysisError(null);
    setBusy(true);
    const id = nextId.current++;
    setTurns((all) => [...all, { id, question: text }]);
    if (override === undefined) setQuestion("");
    try {
      let sid = sessionId;
      if (sid === null) {
        setBusy(true);
        const made = await apiHooks.createSession.mutateAsync(v);
        if (controller.signal.aborted) return;
        sid = made.session_id;
        setBusy(false);
        if (made.awaiting_confirmation) {
          setConfirm({
            sessionId: sid,
            question: text,
            analyze,
            mode,
            resultId,
            view: v,
            preview: made.payload_preview as unknown as {
              role: string;
              content: string;
            }[],
          });
          return;
        }
        setSessionId(sid);
      }
      await runTurn(sid, text, id, analyze, controller, v, mode, resultId);
    } catch (err) {
      if (controller.signal.aborted) return;
      setBusy(false);
      patch(id, {
        error:
          err instanceof Error ? err.message : "The assistant could not start.",
      });
    }
  };

  const confirmAndSend = async () => {
    if (!confirm) return;
    const {
      sessionId: sid,
      question: text,
      analyze,
      view: v,
      mode,
      resultId,
    } = confirm;
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    setConfirm(null);
    try {
      await apiHooks.confirmSession.mutateAsync(sid);
      if (controller.signal.aborted) return;
      setSessionId(sid);
      const last = turns[turns.length - 1];
      if (last)
        await runTurn(
          sid,
          text,
          last.id,
          analyze,
          controller,
          v,
          mode,
          resultId,
        );
    } catch (err) {
      if (controller.signal.aborted) return;
      setBusy(false);
      const last = turns[turns.length - 1];
      if (last)
        patch(last.id, {
          error:
            err instanceof Error
              ? err.message
              : "The assistant could not start.",
        });
    }
  };

  const undoOne = async (turnId: number, index: number) => {
    const turn = turns.find((t) => t.id === turnId);
    const item = turn?.applied?.[index];
    if (!turn || !item || item.undone) return;
    await item.undo();
    patch(turnId, {
      applied: turn.applied?.map((a, i) =>
        i === index ? { ...a, undone: true } : a,
      ),
    });
  };

  const undoAll = async (turnId: number) => {
    const turn = turns.find((t) => t.id === turnId);
    if (!turn?.applied) return;
    for (const a of [...turn.applied].reverse()) {
      if (!a.undone) await a.undo();
    }
    patch(turnId, {
      applied: turn.applied.map((a) => ({ ...a, undone: true })),
    });
  };

  const runForecast = async (turnId: number, index: number) => {
    const turn = turns.find((t) => t.id === turnId);
    const item = turn?.pending?.[index];
    if (!turn || !item || instrumentId === undefined) return;
    const a = item.action;
    try {
      await api("post", "/forecasts", {
        body: {
          model_id: String(a.model_id),
          instrument_id: instrumentId,
          tf: typeof a.tf === "string" ? a.tf : tf,
          ...(source ? { source } : {}),
          context_bars: 256,
          horizon: Number(a.horizon ?? 12),
          adjust: "split",
          sessions: "regular",
          volume: "auto",
          backend: "auto",
        },
      });
      props.onForecastStarted?.();
      patch(turnId, {
        pending: turn.pending?.map((p, i) =>
          i === index ? { ...p, state: "started" } : p,
        ),
      });
    } catch {
      patch(turnId, {
        pending: turn.pending?.map((p, i) =>
          i === index ? { ...p, state: "failed" } : p,
        ),
      });
    }
  };

  const currentRange = (range: AssistantPanelProps["range"] | undefined) =>
    Boolean(
      range && props.range?.from === range.from && props.range.to === range.to,
    );

  const applyDraft = async (turn: Turn) => {
    if (
      !scope ||
      !turn.draft ||
      applyingAnalysis ||
      !turn.range ||
      activeRange.current?.from !== turn.range.from ||
      activeRange.current.to !== turn.range.to
    )
      return;
    setApplyingAnalysis(true);
    setAnalysisError(null);
    try {
      await analysis.apply(scope, turn.draft.draft_id);
      patch(turn.id, { draft: null, reply: "Chart overlay applied." });
    } catch (error) {
      setAnalysisError(
        error instanceof Error ? error.message : "Could not apply the overlay.",
      );
    } finally {
      setApplyingAnalysis(false);
    }
  };

  const undoAnalysis = async () => {
    if (!scope || !snapshot) return;
    setUndoing(true);
    setAnalysisError(null);
    try {
      await analysis.undo(scope, snapshot.revision);
    } catch (err) {
      setAnalysisError(
        err instanceof Error ? err.message : "Could not undo the analysis.",
      );
    } finally {
      setUndoing(false);
    }
  };
  const startAnalysis = () => {
    void send("Analyze this chart", true);
  };

  const blocked = llm.data && !llm.data.can_send ? llm.data.blocked_by : null;
  const items = drawings.data ?? [];

  if (instrumentId === undefined || datasetKey === null)
    return <p className="q-asst-note q-asst-empty">{COPY.noAsset}</p>;

  const previewing = turns.at(-1)?.draft != null;
  const savedAnalysis = snapshot ? (
    <AnalysisCard
      snapshot={snapshot}
      tf={tf}
      precision={props.precision ?? 2}
      historical={props.range?.to !== snapshot.visible_through_ms}
      hidden={props.overlayHidden ?? false}
      undoDisabled={busy || undoing}
      refreshDisabled={
        busy || undoing || confirm !== null || blocked !== null || !props.range
      }
      onToggle={() => props.onToggleOverlay?.()}
      onPlot={
        props.range?.from === snapshot.visible_from_ms &&
        props.range.to === snapshot.visible_through_ms
          ? props.onPlotSetup
          : undefined
      }
      plottedSetup={props.plottedSetup}
      onUndo={() => {
        void undoAnalysis();
      }}
      onRefresh={startAnalysis}
    />
  ) : null;

  return (
    <div className="q-asst" aria-label={COPY.title}>
      <div className="q-asst-bar">
        <span className="q-asst-title">
          {props.symbol ? `${props.symbol} · ${tf}` : tf}
        </span>
        <Button
          size="compact"
          className="q-asst-analyze"
          disabled={
            !props.range || busy || confirm !== null || blocked !== null
          }
          onClick={startAnalysis}
        >
          Analyze chart
        </Button>
        <Button
          icon={Plus}
          size="compact"
          variant="quiet"

          disabled={busy || (turns.length === 0 && confirm === null)}
          onClick={() => {
            setTurns([]);
            setSessionId(null);
            setConfirm(null);
          }}
        >
          {COPY.newChat}
        </Button>
      </div>
      <div className="q-asst-context">
        {source} · {sessions === "regular" ? "Regular hours" : "All hours"}
        {props.range && (
          <>
            {" "}
            · {formatBarTime(props.range.from, tf)} to{" "}
            {formatBarTime(props.range.to, tf)}
          </>
        )}
      </div>
      <div className="q-asst-workflows">
        <Button
          size="compact"
          variant="quiet"
          disabled={!props.range || busy || !!confirm || !!blocked}
          onClick={() => {
            void send("Compare timeframes", false, "timeframe_brief");
          }}
        >
          Compare timeframes
        </Button>
        <Button
          size="compact"
          variant="quiet"
          disabled={!props.range || busy || !!confirm || !!blocked}
          onClick={() => {
            void send("Compare hypothetical setups", false, "setup_comparison");
          }}
        >
          Compare setups
        </Button>
      </div>
      <div
        className="q-thread q-asst-thread"
        ref={threadRef}
        aria-live="polite"
      >
        {turns.length === 0 && !snapshot && (
          <div className="q-start q-asst-start">
            <p className="q-asst-intro">{COPY.intro}</p>
            <p className="q-start-title">{COPY.examplesTitle}</p>
            <div className="q-start-examples">
              {COPY.examples.map((ex) => (
                <button
                  key={ex}
                  type="button"
                  className="q-press q-example"
                  onClick={() => {
                    setQuestion(ex);
                  }}
                >
                  {ex}
                </button>
              ))}
            </div>
          </div>
        )}
        {previewing && savedAnalysis && (
          <details className="q-asst-card">
            <summary>Previously applied analysis</summary>
            {savedAnalysis}
          </details>
        )}
        {turns.map((t) => (
          <div key={t.id} className="q-turn q-enter">
            <p className="q-bubble q-bubble-user q-enter">{t.question}</p>
            {t.error && (
              <p role="alert" className="q-asst-error">
                {t.error}
              </p>
            )}
            {t.reply && (
              <div className="q-asst-msg q-enter">
                <span className="q-asst-who">{COPY.assistantName}</span>
                <p className="q-asst-reply">{t.reply}</p>
              </div>
            )}
            {t.draft && (
              <AnalysisCard
                snapshot={t.draft.snapshot}
                tf={tf}
                precision={props.precision ?? 2}
                historical={false}
                hidden={false}
                undoDisabled
                refreshDisabled
                onApply={() => {
                  void applyDraft(t);
                }}
                applyDisabled={
                  busy || applyingAnalysis || !currentRange(t.range)
                }
                onPlot={currentRange(t.range) ? props.onPlotSetup : undefined}
                plottedSetup={props.plottedSetup}
              />
            )}
            {t.comparison && (
              <ComparisonCard
                result={t.comparison}
                tf={tf}
                precision={props.precision ?? 2}
                plottedSetup={props.plottedSetup}
                onPlot={currentRange(t.range) ? props.onPlotSetup : undefined}
              />
            )}
            {(t.comparison ?? t.draft) && !currentRange(t.range) && (
              <p className="q-asst-note">
                The chart range changed. Run this again to update the chart.
              </p>
            )}
            {t.resultId != null && (
              <Button
                size="compact"
                variant="quiet"
                disabled={busy || !!confirm || !!blocked}
                onClick={() => {
                  void send(
                    setupFollowUp(t.comparison) ??
                      "What evidence matters most in this result?",
                    false,
                    undefined,
                    t.resultId ?? undefined,
                  );
                }}
              >
                {setupFollowUp(t.comparison) ?? "Explain the evidence"}
              </Button>
            )}
            {t.fellBack && <p className="q-asst-note">{COPY.fellBack}</p>}
            {t.applied && t.applied.length > 0 && (
              <ul className="q-asst-actions q-enter" aria-label={COPY.done}>
                {t.applied.map((a, i) => (
                  <li key={`${String(i)}-${a.label}`} data-undone={a.undone}>
                    <span className="q-asst-glyph" aria-hidden="true">
                      {a.undone ? "↺" : "✓"}
                    </span>
                    <span className="q-asst-label">{a.label}</span>
                    <Button
                      variant="quiet"
                      disabled={a.undone}
                      onClick={() => {
                        void undoOne(t.id, i);
                      }}
                    >
                      {a.undone ? COPY.undone : COPY.undo}
                    </Button>
                  </li>
                ))}
                {t.applied.length > 1 && (
                  <li className="q-asst-undoall">
                    <Button
                      variant="quiet"
                      onClick={() => {
                        void undoAll(t.id);
                      }}
                    >
                      {COPY.revertAll}
                    </Button>
                  </li>
                )}
              </ul>
            )}
            {t.pending?.map((p, i) => (
              <div
                key={`${String(i)}-${p.label}`}
                className="q-asst-card q-enter"
                role="group"
              >
                <strong>{COPY.forecastTitle}</strong>
                <p>
                  {p.label}. {COPY.forecastBody}
                </p>
                {p.state === "started" ? (
                  <p role="status">{COPY.forecastStarted}</p>
                ) : (
                  <Button
                    onClick={() => {
                      void runForecast(t.id, i);
                    }}
                  >
                    {COPY.forecastRun}
                  </Button>
                )}
                {p.state === "failed" && (
                  <p role="alert">The forecast could not be started.</p>
                )}
              </div>
            ))}
            {t.rejected && t.rejected.length > 0 && (
              <ul className="q-asst-rejected" aria-label={COPY.rejectedTitle}>
                {t.rejected.map((r, i) => (
                  <li key={`${String(i)}-${r.type}`}>
                    <span className="q-asst-glyph" aria-hidden="true">
                      –
                    </span>
                    <span>{r.reason}</span>
                  </li>
                ))}
              </ul>
            )}
            {t.evidence && t.evidence.length > 0 && (
              <details className="q-asst-evidence">
                <summary>
                  {COPY.evidence} ({t.evidence.length})
                </summary>
                <ul>
                  {t.evidence.map((ev, i) => (
                    <li key={`${String(i)}-${String(ev.id)}`}>
                      <strong>{String(ev.id)}</strong> {String(ev.tool)} ·{" "}
                      {String(ev.kind)}
                      <pre className="q-asst-json">
                        {JSON.stringify(ev.summary, null, 2)}
                      </pre>
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </div>
        ))}
        {!previewing && savedAnalysis}
        {analysisError && (
          <p role="alert" className="q-asst-error">
            {analysisError}
          </p>
        )}
        {confirm && (
          <div
            className="q-asst-card q-enter"
            role="group"
            aria-label={COPY.confirmTitle}
          >
            <strong>{COPY.confirmTitle}</strong>
            <p>{COPY.confirmBody}</p>
            <details>
              <summary>{COPY.payload}</summary>
              <pre className="q-asst-json">
                {JSON.stringify(confirm.preview, null, 2)}
              </pre>
            </details>
            <div className="q-asst-row">
              <Button
                onClick={() => {
                  void confirmAndSend();
                }}
              >
                {COPY.confirm}
              </Button>
              <Button
                onClick={() => {
                  setConfirm(null);
                  setSessionId(null);
                }}
              >
                {COPY.cancel}
              </Button>
            </div>
          </div>
        )}
        {busy && (
          <>
            <Working label={COPY.sending} phrases={COPY.working} />
            <Button
              size="compact"
              variant="quiet"
              disabled={applyingAnalysis}
              onClick={() => {
                request.current?.abort();
                request.current = null;
                setBusy(false);
                const last = turns.at(-1);
                if (last) patch(last.id, { error: "Request canceled." });
              }}
            >
              Cancel request
            </Button>
          </>
        )}
      </div>
      <details className="q-asst-drawings">
        <summary>
          {COPY.drawingsTitle} ({items.length})
        </summary>
        {items.length === 0 ? (
          <p className="q-asst-note">{COPY.noDrawings}</p>
        ) : (
          <ul>
            {items.map((d: Drawing) => (
              <li key={d.id}>
                <span>
                  <span
                    className="q-asst-swatch"
                    aria-hidden="true"
                    style={{ background: drawingColor(d.color, palette) }}
                  />
                  {COPY.aiDrawn}: {d.color ? `${d.color} ` : ""}
                  {d.shape} · {d.label}
                  {d.points[0] ? ` · ${String(d.points[0].price)}` : ""}
                </span>
                <Button
                  icon={Trash2}
                  size="compact"
                  variant="destructive"

                  onClick={() => {
                    void apiHooks.deleteDrawing(d.id);
                  }}
                >
                  {COPY.delete}
                </Button>
              </li>
            ))}
          </ul>
        )}
      </details>
      {blocked && (
        <p className="q-asst-notice" role="status">
          {COPY.blocked[blocked] ?? blocked}
        </p>
      )}
      {turns.length > 0 && !busy && confirm === null && (
        <div className="q-asst-quick" aria-label={COPY.quickTitle}>
          {COPY.quick.map((q) => (
            <button
              key={q}
              type="button"
              className="q-press q-example"
              disabled={blocked !== null}
              onClick={() => {
                void send(q);
              }}
            >
              {q}
            </button>
          ))}
        </div>
      )}
      {pin && (
        <p className="q-asst-pin">
          <span>
            {COPY.pinned}{" "}
            {new Date(pin.ts).toISOString().slice(0, 16).replace("T", " ")} UTC
            · {pin.price}
          </span>
          <button
            type="button"
            className="q-press q-asst-pin-clear"
            aria-label={COPY.pinClear}
            onClick={() => {
              useUi.getState().setAssetPin(null);
            }}
          >
            ×
          </button>
        </p>
      )}
      <Composer
        value={question}
        onChange={setQuestion}
        onSubmit={() => {
          void send();
        }}
        label="Ask the assistant"
        placeholder={COPY.placeholder}
        hint={COPY.hint}
        sendLabel={COPY.send}
        busyLabel={COPY.sending}
        busy={busy}
        disabled={confirm !== null || blocked !== null}
      />
    </div>
  );
}
