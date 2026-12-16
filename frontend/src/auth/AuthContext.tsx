import { useQuery, useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useMemo, type ReactNode } from "react";
import { api, ApiError } from "../api/client";
import type { Me } from "../api/types";

type AuthState = {
  me: Me | null;
  loading: boolean;
  /** Nach Anmeldung oder Profiländerung den Benutzer neu laden. */
  refresh: () => Promise<void>;
  setMe: (me: Me | null) => void;
  logout: () => Promise<void>;
};

const AuthContext = createContext<AuthState | null>(null);
export const ME_KEY = ["auth", "me"] as const;

async function fetchMe(): Promise<Me | null> {
  try {
    return await api.get<Me>("/auth/me");
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) return null;
    throw err;
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  // Regelmäßig und beim Zurückkehren zum Tab prüfen, ob die Sitzung noch gilt, z. B.
  // nachdem sie auf einem anderen Gerät beendet wurde.
  const query = useQuery({
    queryKey: ME_KEY,
    queryFn: fetchMe,
    staleTime: 30_000,
    refetchInterval: 60_000,
    refetchOnWindowFocus: true,
  });

  const refresh = useCallback(async () => {
    await queryClient.invalidateQueries({ queryKey: ME_KEY });
  }, [queryClient]);

  const setMe = useCallback(
    (me: Me | null) => queryClient.setQueryData(ME_KEY, me),
    [queryClient],
  );

  const logout = useCallback(async () => {
    try {
      await api.post("/auth/logout");
    } finally {
      // Erst den Benutzer zurücksetzen (aktive Beobachter werden benachrichtigt und die
      // Routen leiten zur Anmeldung um), dann alle übrigen zwischengespeicherten Daten
      // verwerfen. Ein pauschales clear() würde die laufende Abfrage vom Beobachter
      // trennen; die Oberfläche bliebe dann mit veralteten Daten angemeldet.
      queryClient.setQueryData(ME_KEY, null);
      queryClient.removeQueries({
        predicate: (q) => !(q.queryKey[0] === ME_KEY[0] && q.queryKey[1] === ME_KEY[1]),
      });
    }
  }, [queryClient]);

  const value = useMemo<AuthState>(
    () => ({ me: query.data ?? null, loading: query.isPending, refresh, setMe, logout }),
    [query.data, query.isPending, refresh, setMe, logout],
  );
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth außerhalb von AuthProvider");
  return ctx;
}
