/**
 * Settings: one column of sections, each saving through `useUpdateSettings` (the network
 * mode and the profile through their own engine routes). A failed save shows the engine's
 * message and hint inline, under the section it belongs to.
 */

import "./settings.css";

import { type KeyboardEvent, type ReactNode, useId, useState } from "react";

import { Button } from "../../design/primitives";
import { AiSection } from "./AiSection";
import { AlpacaKeyForm } from "../../shared/AlpacaKeyForm";
import { useChangeAppearance } from "../../shared/changeAppearance";
import { useModeChange } from "../../shared/modeChange";
import { ProfileControl } from "../../shared/ProfileControl";
import {
  type Settings as SettingsData,
  type SettingsPatch,
  useSettings,
  useUpdateSettings,
} from "../../shared/settings";
import { ErrorState, type StateError } from "../../shared/states";
import type { NetworkMode } from "../../shell/labels";
import { TIMEFRAMES } from "../AssetWorkspace/data";

const MIN_DAYS = 7;
const MAX_DAYS = 365;

interface Choice<T extends string> {
  value: T;
  label: string;
  note?: string;
}

const THEMES: Choice<SettingsData["theme"]>[] = [
  { value: "dark", label: "Dark" },
  { value: "daylight", label: "Daylight" },
];
const UPDOWN: Choice<SettingsData["updown"]>[] = [
  { value: "standard", label: "Standard" },
  { value: "colorblind", label: "Colour-blind safe" },
];
const ZONES: Choice<SettingsData["display_tz"]>[] = [
  { value: "exchange", label: "Exchange time" },
  { value: "local", label: "Local" },
  { value: "utc", label: "UTC" },
];
const SESSIONS: Choice<SettingsData["sessions"]>[] = [
  { value: "regular", label: "Regular" },
  { value: "all", label: "Extended" },
];
const MODES: Choice<NetworkMode>[] = [
  {
    value: "offline",
    label: "Offline",
    note: "Sends nothing. Data on this Mac stays usable.",
  },
  {
    value: "sync",
    label: "Sync",
    note: "Fetches data from providers when you ask or a sync runs.",
  },
  {
    value: "hybrid",
    label: "Hybrid",
    note: "Same as Sync in this phase; cloud features join it later.",
  },
];

export function Settings() {
  const settings = useSettings();
  const data = settings.data;
  return (
    <div className="q-settings">
      <div className="q-settings-column">
        {settings.error && (
          <ErrorState
            error={settings.error}
            retry={() => {
              void settings.refetch();
            }}
          />
        )}
        {data && (
          <>
            <Appearance data={data} />
            <ChartSection data={data} />
          </>
        )}
        <Section title="Resources" note="Applies from the next task">
          <ProfileControl />
        </Section>
        {data && <Network data={data} />}
        <Section title="Provider keys">
          <AlpacaKeyForm />
        </Section>
        {data && (
          <Section title="AI" note="Needs Hybrid mode">
            <AiSection data={data} />
          </Section>
        )}
        {data && <Privacy data={data} />}
      </div>
    </div>
  );
}

function Section({
  title,
  note,
  children,
}: {
  title: string;
  note?: string;
  children: ReactNode;
}) {
  const id = useId();
  return (
    <section className="q-settings-section" aria-labelledby={id}>
      <header className="q-settings-head">
        <h2 id={id} className="q-settings-title">
          {title}
        </h2>
        {note && <span className="q-settings-note">{note}</span>}
      </header>
      {children}
    </section>
  );
}

function Failure({ error }: { error: StateError | null }) {
  return error === null ? null : <ErrorState error={error} />;
}

function Choices<T extends string>({
  label,
  value,
  options,
  onChange,
  disabled,
}: {
  label: string;
  value: T;
  options: readonly Choice<T>[];
  onChange: (value: T) => void;
  disabled?: boolean;
}) {
  // One tab stop: the checked choice (the first when none is). Arrow keys move and select,
  // wrapping; Home and End go to the ends (the ARIA radio group pattern). While a change
  // is saving the choices are aria-disabled, not disabled, so focus stays in the group.
  const checked = options.findIndex((o) => o.value === value);
  const stop = checked < 0 ? 0 : checked;
  const move = (e: KeyboardEvent<HTMLDivElement>) => {
    const n = options.length;
    const from = options.findIndex(
      (_, i) => e.currentTarget.children[i] === document.activeElement,
    );
    if (from < 0 || n === 0) return;
    let to: number;
    switch (e.key) {
      case "ArrowRight":
      case "ArrowDown":
        to = (from + 1) % n;
        break;
      case "ArrowLeft":
      case "ArrowUp":
        to = (from - 1 + n) % n;
        break;
      case "Home":
        to = 0;
        break;
      case "End":
        to = n - 1;
        break;
      default:
        return;
    }
    e.preventDefault();
    if (disabled === true) return;
    const next = options[to];
    if (next === undefined) return;
    (e.currentTarget.children[to] as HTMLElement | undefined)?.focus();
    if (next.value !== value) onChange(next.value);
  };
  return (
    <div
      role="radiogroup"
      aria-label={label}
      className="q-choices"
      onKeyDown={move}
    >
      {options.map((o, i) => (
        <button
          key={o.value}
          type="button"
          role="radio"
          aria-checked={o.value === value}
          tabIndex={i === stop ? 0 : -1}
          aria-disabled={disabled === true ? true : undefined}
          className="q-choice"
          onClick={() => {
            if (disabled !== true && o.value !== value) onChange(o.value);
          }}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="q-settings-row">
      <span className="q-settings-label">{label}</span>
      <div className="q-settings-control">{children}</div>
    </div>
  );
}

/** One save through `PUT /settings`, with its own inline error. */
function useSave() {
  const update = useUpdateSettings();
  return {
    save: (patch: SettingsPatch, revert?: () => void) => {
      update.mutate(patch, {
        onError: () => {
          revert?.();
        },
      });
    },
    error: update.error,
    pending: update.isPending,
  };
}

function Appearance({ data }: { data: SettingsData }) {
  const { change, error, pending } = useChangeAppearance();
  return (
    <Section title="Appearance">
      <Row label="Theme">
        <Choices
          label="Theme"
          value={data.theme}
          options={THEMES}
          disabled={pending}
          onChange={(theme) => {
            change({ theme });
          }}
        />
      </Row>
      <Row label="Up and down colours">
        <Choices
          label="Up and down colours"
          value={data.updown}
          options={UPDOWN}
          disabled={pending}
          onChange={(updown) => {
            change({ updown });
          }}
        />
        <p className="q-preview" aria-label="Preview">
          <span className="q-preview-rise">▲ +1.24%</span>
          <span className="q-preview-fall">▼ −0.86%</span>
        </p>
      </Row>
      <Failure error={error} />
    </Section>
  );
}

function ChartSection({ data }: { data: SettingsData }) {
  const { save, error } = useSave();
  const tfId = useId();
  return (
    <Section title="Chart">
      <Row label="Display time zone">
        <Choices
          label="Display time zone"
          value={data.display_tz}
          options={ZONES}
          onChange={(display_tz) => {
            save({ display_tz });
          }}
        />
      </Row>
      <Row label="Default timeframe">
        <label className="q-visually-hidden" htmlFor={tfId}>
          Default timeframe
        </label>
        <select
          id={tfId}
          className="q-input q-select"
          value={data.default_tf}
          onChange={(e) => {
            save({ default_tf: e.target.value });
          }}
        >
          {!(TIMEFRAMES as readonly string[]).includes(data.default_tf) && (
            <option value={data.default_tf}>{data.default_tf}</option>
          )}
          {TIMEFRAMES.map((tf) => (
            <option key={tf} value={tf}>
              {tf}
            </option>
          ))}
        </select>
      </Row>
      <Row label="Sessions">
        <Choices
          label="Sessions"
          value={data.sessions}
          options={SESSIONS}
          onChange={(sessions) => {
            save({ sessions });
          }}
        />
      </Row>
      <Failure error={error} />
    </Section>
  );
}

function Network({ data }: { data: SettingsData }) {
  const modeChange = useModeChange();
  const mode = data.network_mode;

  return (
    <Section title="Network">
      <Choices
        label="Network"
        value={mode}
        options={MODES}
        disabled={modeChange.pending}
        onChange={(next) => {
          void modeChange.choose(next);
        }}
      />
      <ul className="q-mode-notes">
        {MODES.map((m) => (
          <li key={m.value} data-current={m.value === mode}>
            <span className="q-settings-mode-name">{m.label}</span> {m.note}
          </li>
        ))}
      </ul>
      <Failure error={modeChange.error} />
      {modeChange.dialog}
    </Section>
  );
}

function Privacy({ data }: { data: SettingsData }) {
  const { save, error, pending } = useSave();
  const id = useId();
  const [text, setText] = useState(String(data.audit_retention_days));
  const [problem, setProblem] = useState<string | null>(null);
  const submit = () => {
    const days = Number(text);
    if (
      text.trim() === "" ||
      !Number.isInteger(days) ||
      days < MIN_DAYS ||
      days > MAX_DAYS
    ) {
      setProblem(
        `Enter a whole number of days from ${String(MIN_DAYS)} to ${String(MAX_DAYS)}.`,
      );
      return;
    }
    setProblem(null);
    save({ audit_retention_days: days });
  };
  return (
    <Section title="Privacy">
      <form
        className="q-settings-row"
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
        noValidate
      >
        <label className="q-settings-label" htmlFor={id}>
          Keep the audit log for (days)
        </label>
        <div className="q-settings-control">
          <input
            id={id}
            className="q-input q-days"
            inputMode="numeric"
            value={text}
            aria-invalid={problem !== null}
            onChange={(e) => {
              setText(e.target.value);
            }}
          />
          <Button type="submit" disabled={pending}>
            Save retention
          </Button>
        </div>
      </form>
      {problem !== null && (
        <p className="q-settings-problem" role="alert">
          {problem}
        </p>
      )}
      <Failure error={error} />
    </Section>
  );
}
