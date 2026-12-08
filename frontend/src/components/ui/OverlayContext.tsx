import { createContext, useCallback, useContext, useMemo, useState, type ReactNode } from 'react';


interface OverlayEntry {
  id: string;
  kind: string;
}

interface OverlayContextValue {
  openOverlays: OverlayEntry[];
  hasOpenOverlay: boolean;
  openOverlay: (id: string, kind?: string) => () => void;
}

const OverlayContext = createContext<OverlayContextValue | null>(null);

export function OverlayProvider({ children }: { children: ReactNode }) {
  const [openOverlays, setOpenOverlays] = useState<OverlayEntry[]>([]);

  const openOverlay = useCallback((id: string, kind: string = 'dialog') => {
    setOpenOverlays((prev) => {
      if (prev.some((entry) => entry.id === id)) return prev;
      return [...prev, { id, kind }];
    });
    return () => {
      setOpenOverlays((prev) => prev.filter((entry) => entry.id !== id));
    };
  }, []);

  const value = useMemo<OverlayContextValue>(
    () => ({
      openOverlays,
      hasOpenOverlay: openOverlays.length > 0,
      openOverlay,
    }),
    [openOverlays, openOverlay]
  );

  return <OverlayContext.Provider value={value}>{children}</OverlayContext.Provider>;
}

export function useOverlayHost() {
  const context = useContext(OverlayContext);
  return useCallback(
    (id: string, kind?: string) => {
      if (!context) return () => {};
      return context.openOverlay(id, kind);
    },
    [context]
  );
}

export function useOverlayPresence() {
  const context = useContext(OverlayContext);
  if (!context) return null;
  return { hasOpenOverlay: context.hasOpenOverlay, openOverlays: context.openOverlays };
}
