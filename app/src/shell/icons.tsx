import {
  CandlestickChart,
  ChartSpline,
  Cpu,
  Database,
  FileText,
  Gauge,
  Layers,
  List,
  ScanSearch,
  Settings2,
  TextSearch,
  type LucideIcon,
} from "lucide-react";
import type { Screen } from "../state/ui";

export const SCREEN_ICONS: Readonly<Record<Screen, LucideIcon>> = {
  dashboard: Gauge,
  asset: CandlestickChart,
  watchlists: List,
  scanner: ScanSearch,
  research: TextSearch,
  data: Database,
  lab: ChartSpline,
  models: Layers,
  system: Cpu,
  logs: FileText,
  settings: Settings2,
};
