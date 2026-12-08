import { createContext, useContext } from "react";

export interface AuthUser {
  id: number;
  role: "ADMIN" | "USER";
  isDemo: boolean;
}

export interface AuthContextValue {
  user: AuthUser | null;
  token: string | null;
  authReady: boolean;
  setToken: (token: string | null) => void;
  logout: () => void;
}

export const AuthContext = createContext<AuthContextValue | null>(null);

export const useAuth = () => {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth must be used within AuthProvider");
  return context;
};
