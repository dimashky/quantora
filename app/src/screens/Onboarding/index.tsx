/**
 * First-run onboarding, shown in place of the rail screens until `settings.onboarded` is
 * true (design §7): welcome, network mode, Alpaca key, profile, first symbol.
 *
 * Back and Next move between steps and Esc does nothing. Focus moves to each step's heading
 * when the step changes. Finish saves `onboarded: true` and then opens Asset on the chosen
 * symbol, Data -> Import when an import was planned, or the Dashboard.
 */

import { ArrowLeft, ArrowRight } from "lucide-react";
import "./onboarding.css";

import { useEffect, useRef, useState } from "react";

import { Button } from "../../design/primitives";
import { useUpdateSettings } from "../../shared/settings";
import { ErrorState } from "../../shared/states";
import { useDataTab } from "../../state/dataTab";
import { useUi } from "../../state/ui";
import {
  type ChosenSymbol,
  KeyStep,
  ModeStep,
  ProfileStep,
  SymbolStep,
  WelcomeStep,
} from "./steps";

const STEPS = [
  "Welcome",
  "Network mode",
  "Alpaca key",
  "Profile",
  "First symbol",
] as const;

export function Onboarding() {
  const [step, setStep] = useState(0);
  const [keySaved, setKeySaved] = useState(false);
  const [chosen, setChosen] = useState<ChosenSymbol | null>(null);
  const [importPlanned, setImportPlanned] = useState(false);
  const headingRef = useRef<HTMLHeadingElement>(null);
  const save = useUpdateSettings();

  useEffect(() => {
    headingRef.current?.focus();
  }, [step]);

  const last = step === STEPS.length - 1;
  const title = STEPS[step] ?? STEPS[0];

  const finish = async () => {
    try {
      await save.mutateAsync({ onboarded: true });
    } catch {
      return; // shown below from `save.error`
    }
    // Navigation lives in zustand, so it still applies once this screen has been replaced.
    if (chosen) {
      useUi.getState().setAssetInstrument(chosen.id);
      useUi.getState().setScreen("asset");
    } else if (importPlanned) {
      useUi.getState().setScreen("data");
      useDataTab.getState().open("import");
    } else {
      useUi.getState().setScreen("dashboard");
    }
  };

  const nextLabel = last
    ? "Finish"
    : step === 2 && !keySaved
      ? "Skip for now"
      : "Next";

  return (
    <section className="q-onboarding" aria-label="Set up Quantora">
      <div className="q-ob-column">
        <p className="q-ob-progress">
          {`Step ${String(step + 1)} of ${String(STEPS.length)}`}
        </p>
        <h2
          ref={headingRef}
          tabIndex={-1}
          className="q-ob-title q-workspace-heading"
        >
          {title}
        </h2>
        <div key={step} className="q-ob-body q-result-arrive">
          {step === 0 && <WelcomeStep />}
          {step === 1 && <ModeStep />}
          {step === 2 && (
            <KeyStep
              onSaved={() => {
                setKeySaved(true);
              }}
            />
          )}
          {step === 3 && <ProfileStep />}
          {step === 4 && (
            <SymbolStep
              chosen={chosen}
              onChoose={setChosen}
              importPlanned={importPlanned}
              onImportPlanned={setImportPlanned}
            />
          )}
        </div>
        {save.error !== null && <ErrorState error={save.error} />}
        <div className="q-ob-nav q-workspace-header">
          <Button
            icon={ArrowLeft}
            disabled={step === 0}
            onClick={() => {
              setStep(step - 1);
            }}
          >
            Back
          </Button>
          <Button
            variant="primary"
            icon={ArrowRight}
            disabled={save.isPending}
            aria-busy={save.isPending}
            onClick={() => {
              if (last) void finish();
              else setStep(step + 1);
            }}
          >
            {nextLabel}
          </Button>
        </div>
      </div>
    </section>
  );
}
