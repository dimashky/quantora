import { type QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { TooltipProvider } from "./design/primitives";
import { CommandPalette } from "./palette/CommandPalette";
import { useAppearance } from "./shared/appearance";
import { Layout } from "./shell/Layout";

/** Mounted inside the providers so it can read the settings query. */
function AppearanceSync() {
  useAppearance();
  return null;
}

export function App({ queryClient }: { queryClient: QueryClient }) {
  return (
    <QueryClientProvider client={queryClient}>
      <TooltipProvider>
        <AppearanceSync />
        <Layout />
        <CommandPalette />
      </TooltipProvider>
    </QueryClientProvider>
  );
}
