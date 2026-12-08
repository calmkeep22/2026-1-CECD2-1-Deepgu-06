import axios from "axios";
import { getAccessToken, setAccessToken } from "./authSession";

const apiBase = import.meta.env.VITE_API_URL || "";

const client = axios.create({
  baseURL: apiBase,
  withCredentials: true,
});

let refreshPromise: Promise<string> | null = null;

const refreshAccessToken = () => {
  if (!refreshPromise) {
    refreshPromise = axios.post(
      `${apiBase}/api/auth/refresh`,
      {},
      { withCredentials: true },
    ).then((response) => {
      const token = response.data.data.access_token as string;
      setAccessToken(token);
      return token;
    }).finally(() => {
      refreshPromise = null;
    });
  }
  return refreshPromise;
};

client.interceptors.request.use((config) => {
  const token = getAccessToken();
  if (token) config.headers.Authorization = `Bearer ${token}`;
  return config;
});

client.interceptors.response.use(
  (res) => res,
  async (err) => {
    const original = err.config as (typeof err.config & { _retry?: boolean }) | undefined;
    const url = String(original?.url || "");
    const authEndpoint = /\/api\/auth\/(login|demo|refresh|logout)$/.test(url);
    if (err.response?.status === 401 && original && !original._retry && !authEndpoint) {
      original._retry = true;
      try {
        const token = await refreshAccessToken();
        original.headers.Authorization = `Bearer ${token}`;
        return client(original);
      } catch {
        setAccessToken(null);
        if (window.location.pathname !== "/login") window.location.href = "/login";
      }
    }
    return Promise.reject(err);
  }
);

interface ApiErrorBody {
  error?: { code?: string; message?: string };
  detail?: string;
}

export function getApiErrorCode(err: unknown): string | undefined {
  if (!axios.isAxiosError<ApiErrorBody>(err)) return undefined;
  return err.response?.data?.error?.code;
}

export function getApiErrorMessage(err: unknown, fallback: string): string {
  if (!axios.isAxiosError<ApiErrorBody>(err)) return fallback;
  const data = err.response?.data;
  const message = data?.error?.message ?? data?.detail;
  return typeof message === "string" ? message : fallback;
}

export default client;
