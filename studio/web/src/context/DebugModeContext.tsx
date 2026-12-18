import { createContext, useContext } from "react";

export interface DebugModeContextValue {
  debugMode: boolean;
  setDebugMode: (next: boolean) => Promise<void>;
  savingDebugMode: boolean;
}

const DEFAULT_DEBUG_CONTEXT: DebugModeContextValue = {
  debugMode: false,
  setDebugMode: async () => undefined,
  savingDebugMode: false,
};

export const DebugModeContext = createContext<DebugModeContextValue>(
  DEFAULT_DEBUG_CONTEXT
);

export const DebugModeProvider = DebugModeContext.Provider;

export function useDebugMode(): DebugModeContextValue {
  return useContext(DebugModeContext);
}
