import { Check as CheckIcon, ChevronDown, X } from "lucide-react";

export function Chevron() {
  return <ChevronDown className="q-chevron" size={12} aria-hidden="true" />;
}

export function Check() {
  return <CheckIcon size={12} aria-hidden="true" />;
}

export function Close() {
  return <X size={12} aria-hidden="true" />;
}
