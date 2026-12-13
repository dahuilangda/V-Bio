import { createContext, useContext, useEffect, useMemo, useRef, useState } from 'react';
import type { AuthLoginInput, AuthRegisterInput, Session } from '../types/models';
import {
  clearSession,
  completeJwtLogin,
  isSuperAdminIdentity,
  loadSession,
  login,
  managementSessionNeedsRefresh,
  register,
  renewManagementSession,
  saveSession,
  SESSION_KEY
} from '../api/authApi';
import { fetchMe } from '../api/authServerApi';

interface AuthContextValue {
  session: Session | null;
  loading: boolean;
  loginAction: (input: AuthLoginInput) => Promise<void>;
  registerAction: (input: AuthRegisterInput) => Promise<void>;
  logoutAction: () => void;
  refreshSession: () => Promise<void>;
  ensureManagementSession: () => Promise<string | null>;
  completeJwtLoginAction: (token: string) => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [session, setSession] = useState<Session | null>(null);
  const [loading, setLoading] = useState(true);
  const authGenerationRef = useRef(0);

  useEffect(() => {
    const existing = loadSession();
    setSession(existing);
    setLoading(false);
  }, []);

  useEffect(() => {
    const syncSession = (event: StorageEvent) => {
      if (event.key !== null && event.key !== SESSION_KEY) return;
      authGenerationRef.current += 1;
      setSession(loadSession());
    };
    window.addEventListener('storage', syncSession);
    return () => window.removeEventListener('storage', syncSession);
  }, []);

  const refreshSession = async () => {
    if (!session) return;
    const gen = authGenerationRef.current;
    let user;
    try {
      user = await fetchMe();
    } catch (err) {
      const status = (err as { status?: number } | null)?.status;
      if (authGenerationRef.current === gen && (status === 401 || status === 403)) {
        clearSession();
        setSession(null);
      }
      return;
    }
    if (authGenerationRef.current !== gen) return;
    if (!user || user.deleted_at) {
      clearSession();
      setSession(null);
      return;
    }
    const isSuperAdmin = isSuperAdminIdentity(user.username, user.email);
    const refreshed: Session = {
      userId: user.id,
      username: user.username,
      name: user.name || user.username,
      email: user.email ?? session.email ?? null,
      avatarUrl: user.avatar_url || session.avatarUrl || null,
      isAdmin: user.is_admin || isSuperAdmin,
      isSuperAdmin,
      loginAt: session.loginAt,
      authProvider: session.authProvider,
      managementToken: session.managementToken || null
    };
    saveSession(refreshed);
    setSession(refreshed);
  };

  const managementRefreshInFlightRef = useRef<Promise<string | null> | null>(null);
  const ensureManagementSession = async (): Promise<string | null> => {
    if (!session?.managementToken) return null;
    if (!managementSessionNeedsRefresh(session.managementToken)) {
      return session.managementToken;
    }
    if (managementRefreshInFlightRef.current) {
      return managementRefreshInFlightRef.current;
    }
    const gen = authGenerationRef.current;
    const snapshot = session;
    const inFlight = (async (): Promise<string | null> => {
      const managementToken = await renewManagementSession(snapshot.managementToken as string);
      if (authGenerationRef.current !== gen) {
        return null;
      }
      const refreshed = { ...snapshot, managementToken };
      saveSession(refreshed);
      setSession(refreshed);
      return managementToken;
    })().finally(() => {
      managementRefreshInFlightRef.current = null;
    });
    managementRefreshInFlightRef.current = inFlight;
    return inFlight;
  };

  const value = useMemo<AuthContextValue>(
    () => ({
      session,
      loading,
      loginAction: async (input) => {
        const next = await login(input);
        authGenerationRef.current += 1;
        setSession(next);
      },
      registerAction: async (input) => {
        const next = await register(input);
        authGenerationRef.current += 1;
        setSession(next);
      },
      logoutAction: () => {
        authGenerationRef.current += 1;
        clearSession();
        setSession(null);
      },
      refreshSession,
      ensureManagementSession,
      completeJwtLoginAction: async (token) => {
        const next = await completeJwtLogin(token);
        authGenerationRef.current += 1;
        setSession(next);
      }
    }),
    [session, loading]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used inside AuthProvider');
  }
  return ctx;
}
