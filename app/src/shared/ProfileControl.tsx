/**
 * The resource profile picker: "Follow this Mac" or a fixed profile. One control, shared by
 * the System monitor and Settings. A failed change shows the engine's message and hint.
 */

import "./profileControl.css";

import {
  PROFILES,
  type ProfileName,
  selectProfile,
  useHardware,
  useSystemStatus,
} from "../screens/SystemMonitor/data";
import { PROFILE_LABELS } from "../shell/labels";
import { Chevron } from "./icons";
import { RadioMenu } from "./RadioMenu";
import { useSetProfile } from "./setProfile";

type ProfileChoice = ProfileName | "auto";

export function ProfileControl() {
  const profile = useSystemStatus(selectProfile).data;
  const suggested = useHardware().data?.suggested_profile;
  const setProfile = useSetProfile();
  const label = profile ? (PROFILE_LABELS[profile.name] ?? profile.name) : "—";
  const suggestedLabel = suggested
    ? (PROFILE_LABELS[suggested] ?? suggested)
    : null;
  const value: ProfileChoice = profile?.override
    ? (profile.name as ProfileName)
    : "auto";
  const options = [
    {
      value: "auto" as const,
      label: suggestedLabel
        ? `Follow this Mac (${suggestedLabel})`
        : "Follow this Mac",
    },
    ...PROFILES.map((p) => ({ value: p, label: PROFILE_LABELS[p] ?? p })),
  ];
  const failure = setProfile.error;
  return (
    <>
      <RadioMenu<ProfileChoice>
        label="Profile"
        value={value}
        options={options}
        onChange={(v) => {
          setProfile.mutate(v === "auto" ? null : v);
        }}
        emptyLabel=""
        trigger={
          <button
            type="button"
            className="q-profile-trigger"
            aria-label={`Profile: ${label}`}
            disabled={!profile}
          >
            <span className="q-profile-name">{label}</span>
            <span className="q-profile-origin">
              {profile?.override ? "Chosen by you" : "Suggested for this Mac"}
            </span>
            <Chevron />
          </button>
        }
      />
      {failure && (
        <div className="q-profile-error" role="alert">
          <p>{failure.message}</p>
          {"hint" in failure && typeof failure.hint === "string" && (
            <p className="q-profile-hint">{failure.hint}</p>
          )}
        </div>
      )}
    </>
  );
}
