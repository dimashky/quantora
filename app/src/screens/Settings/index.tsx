import "./settings.css";

import {
  ChartCandlestick,
  Cpu,
  KeyRound,
  Monitor,
  Network as NetworkIcon,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import {
  type KeyboardEvent,
  type ReactNode,
  useId,
  useRef,
  useState,
} from "react";

import { LoadingStatus } from "../../shared/Activity";
import { Button } from "../../design/primitives";
import { tokens } from "../../design/tokens";
import { AiSection } from "./AiSection";
import { PaletteColorControl } from "./PaletteColorControl";
import { AlpacaKeyForm } from "../../shared/AlpacaKeyForm";
import { useChangeAppearance } from "../../shared/changeAppearance";
import { useModeChange } from "../../shared/modeChange";
import { ProfileControl } from "../../shared/ProfileControl";
import {
  type Settings as SettingsData,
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
    note: "Allows provider sync and configured AI features.",
  },
];

const SECTIONS = {
  appearance: { title: "Appearance", icon: Monitor },
  chart: { title: "Chart", icon: ChartCandlestick },
  resources: { title: "Resources", icon: Cpu },
  network: { title: "Network", icon: NetworkIcon },
  providers: { title: "Provider keys", icon: KeyRound },
  ai: { title: "AI", icon: Sparkles },
  privacy: { title: "Privacy", icon: ShieldCheck },
} as const;

type SectionId = keyof typeof SECTIONS;

export function Settings() {
  const settings = useSettings();
  const data = settings.data;
  const scrollAreaRef = useRef<HTMLDivElement>(null);
  const jumpTo = (section: string) => {
    const scrollArea = scrollAreaRef.current;
    const heading = scrollArea?.querySelector<HTMLElement>(
      `#settings-${section}`,
    );
    const card = heading?.closest("section");
    if (!scrollArea || !heading || !card) return;

    heading.focus({ preventScroll: true });
    // Keep the workspace tabs outside the scroll triggered by a preference shortcut.
    const top =
      card.getBoundingClientRect().top - scrollArea.getBoundingClientRect().top;
    const margin = Number.parseFloat(getComputedStyle(card).scrollMarginTop);
    scrollArea.scrollTop += top - margin;
  };
  return (
    <div className="q-settings" ref={scrollAreaRef}>
      <div className="q-settings-layout">
        {data && (
          <nav className="q-settings-nav" aria-label="Jump to a preference">
            {Object.entries(SECTIONS).map(([id, { title, icon: Icon }]) => (
              <button
                key={id}
                type="button"
                onClick={() => {
                  jumpTo(id);
                }}
              >
                <Icon size={15} aria-hidden="true" />
                {title}
              </button>
            ))}
          </nav>
        )}
        <div className="q-settings-column">
          {settings.error && (
            <ErrorState
              error={settings.error}
              retry={() => void settings.refetch()}
            />
          )}
          {settings.isLoading && <LoadingStatus label="Loading preferences…" />}
          {data && (
            <>
              <Appearance data={data} />
              <ChartSection data={data} />
            </>
          )}
          <Section
            section="resources"
            note="Profile changes apply from the next task."
          >
            <ProfileControl />
          </Section>
          {data && <Network data={data} />}
          <Section
            section="providers"
            note="Manage the Alpaca credentials stored on this Mac."
          >
            <AlpacaKeyForm />
          </Section>
          {data && (
            <Section
              section="ai"
              note="Configure connections, models, and spending limits. AI requests require Hybrid mode."
            >
              <AiSection data={data} />
            </Section>
          )}
          {data && <Privacy data={data} />}
        </div>
      </div>
    </div>
  );
}

function Section({
  section,
  note,
  children,
}: {
  section: SectionId;
  note?: string;
  children: ReactNode;
}) {
  const { title, icon: Icon } = SECTIONS[section];
  const id = `settings-${section}`;
  return (
    <section
      className="q-settings-section q-workspace-panel"
      aria-labelledby={id}
    >
      <header className="q-settings-head">
        <span className="q-settings-section-icon">
          <Icon size={18} aria-hidden="true" />
        </span>
        <div>
          <h2
            id={id}
            tabIndex={-1}
            className="q-settings-title q-workspace-heading"
          >
            {title}
          </h2>
          {note && <p className="q-settings-note q-workspace-note">{note}</p>}
        </div>
      </header>
      <div className="q-settings-body">{children}</div>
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
      className={
        options.some((option) => option.note)
          ? "q-choices q-choices--tiles"
          : "q-choices"
      }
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
          <span className="q-choice-label">{o.label}</span>
          {o.note && <span className="q-choice-note">{o.note}</span>}
        </button>
      ))}
    </div>
  );
}

function Row({
  label,
  htmlFor,
  children,
}: {
  label: string;
  htmlFor?: string;
  children: ReactNode;
}) {
  return (
    <div className="q-settings-row">
      {htmlFor ? (
        <label className="q-settings-label" htmlFor={htmlFor}>
          {label}
        </label>
      ) : (
        <span className="q-settings-label" aria-hidden="true">
          {label}
        </span>
      )}
      <div className="q-settings-control">{children}</div>
    </div>
  );
}

function Appearance({ data }: { data: SettingsData }) {
  const { change, error, pending } = useChangeAppearance();
  const accentId = useId();
  const riseId = useId();
  const themeColors = tokens[data.theme === "daylight" ? "daylight" : "dark"];
  return (
    <Section
      section="appearance"
      note="Choose your theme and colours. Shades adjust for contrast in each theme."
    >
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
      <Row label="Accent colour" htmlFor={accentId}>
        <PaletteColorControl
          id={accentId}
          label="Accent colour"
          role="accent"
          defaultLabel="Mint (default)"
          defaultHex={themeColors.primary}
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
      <Row label="Upward move colour" htmlFor={riseId}>
        <PaletteColorControl
          id={riseId}
          label="Upward move colour"
          role="rise"
          defaultLabel="Green (default)"
          defaultHex={themeColors.rise}
          disabled={data.updown === "colorblind"}
        />
      </Row>
      <Failure error={error} />
    </Section>
  );
}

function ChartSection({ data }: { data: SettingsData }) {
  const { mutate: save, error } = useUpdateSettings();
  const tfId = useId();
  return (
    <Section
      section="chart"
      note="Choose the defaults for opening and reading charts."
    >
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
      <Row label="Default timeframe" htmlFor={tfId}>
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
    <Section
      section="network"
      note="Choose when Quantora can connect to external services."
    >
      <Choices
        label="Network"
        value={mode}
        options={MODES}
        disabled={modeChange.pending}
        onChange={(next) => {
          void modeChange.choose(next);
        }}
      />
      <Failure error={modeChange.error} />
      {modeChange.dialog}
    </Section>
  );
}

function Privacy({ data }: { data: SettingsData }) {
  const update = useUpdateSettings();
  const id = useId();
  const [draft, setDraft] = useState<string | null>(null);
  const saved = String(data.audit_retention_days);
  const text = draft ?? saved;
  const pending = update.isPending;
  const [problem, setProblem] = useState<string | null>(null);
  const submit = () => {
    if (pending || text.trim() === saved) return;
    const days = Number(text);
    if (
      !/^\d+$/.test(text.trim()) ||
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
    update.mutate(
      { audit_retention_days: days },
      {
        onSuccess: () => {
          setDraft(null);
        },
      },
    );
  };
  return (
    <Section
      section="privacy"
      note="Set how long Quantora keeps its local audit log."
    >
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
            aria-describedby={
              problem === null ? `${id}-range` : `${id}-problem`
            }
            readOnly={pending}
            onChange={(e) => {
              setDraft(e.target.value);
              setProblem(null);
              update.reset();
            }}
          />
          <Button
            type="submit"
            variant="primary"
            disabled={pending || text.trim() === saved}
          >
            {pending ? "Saving…" : "Save retention"}
          </Button>
          <span id={`${id}-range`} className="q-settings-note q-workspace-note">
            7–365 days
          </span>
        </div>
      </form>
      {problem !== null && (
        <p id={`${id}-problem`} className="q-settings-problem" role="alert">
          {problem}
        </p>
      )}
      {update.isSuccess && (
        <p className="q-settings-feedback" role="status">
          Retention saved.
        </p>
      )}
      <Failure error={update.error} />
    </Section>
  );
}
