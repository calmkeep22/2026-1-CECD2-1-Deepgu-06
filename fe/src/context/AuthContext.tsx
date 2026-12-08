import { useEffect, useState } from "react";
import { jwtDecode } from "jwt-decode";
import { logoutSession, refreshSession } from "../api/auth";
import { setAccessToken, subscribeAccessToken } from "../api/authSession";
import { AuthContext, type AuthUser } from "./authContextValue";

interface AuthSession {
  token: string;
  user: AuthUser;
}

const decodeUser = (token: string): AuthUser | null => {
  try {
    const decoded = jwtDecode<{ sub: string; role: string; exp?: number; demo?: boolean }>(token);
    const id = Number(decoded.sub);

    if (!Number.isInteger(id) || !["ADMIN", "USER"].includes(decoded.role)) {
      return null;
    }
    if (decoded.exp !== undefined && decoded.exp * 1000 <= Date.now()) {
      return null;
    }

    return { id, role: decoded.role as AuthUser["role"], isDemo: decoded.demo === true };
  } catch {
    return null;
  }
};

export const AuthProvider = ({ children }: { children: React.ReactNode }) => {
  const [session, setSession] = useState<AuthSession | null>(null);
  const [authReady, setAuthReady] = useState(false);

  useEffect(() => {
    const unsubscribe = subscribeAccessToken((token) => {
      const user = token ? decodeUser(token) : null;
      setSession(token && user ? { token, user } : null);
    });
    void refreshSession()
      .then((token) => setAccessToken(token))
      .catch(() => setAccessToken(null))
      .finally(() => setAuthReady(true));
    return unsubscribe;
  }, []);

  const setToken = (t: string | null) => {
    if (!t) {
      setAccessToken(null);
      setSession(null);
      return;
    }

    const user = decodeUser(t);
    if (!user) {
      setAccessToken(null);
      setSession(null);
      return;
    }

    setAccessToken(t);
    setSession({ token: t, user });
  };

  const logout = () => {
    void logoutSession().finally(() => setToken(null));
  };

  return (
    <AuthContext.Provider value={{
      user: session?.user ?? null,
      token: session?.token ?? null,
      authReady,
      setToken,
      logout,
    }}>
      {children}
    </AuthContext.Provider>
  );
};
