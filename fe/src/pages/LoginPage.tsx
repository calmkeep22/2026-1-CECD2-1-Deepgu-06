import { useState } from "react";
import { useNavigate, Link } from "react-router-dom";
import { useAuth } from "../context/authContextValue";
import { demoLogin, login } from "../api/auth";
import { getApiErrorCode, getApiErrorMessage } from "../api/client";

const DEMO_ENABLED = import.meta.env.VITE_DEMO_ENABLED === "true";

const LoginPage = () => {
  const { setToken } = useAuth();
  const navigate = useNavigate();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [demoLoading, setDemoLoading] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setLoading(true);
    try {
      const token = await login({ email, password });
      setToken(token);
      navigate("/stream");
    } catch (err: unknown) {
      const code = getApiErrorCode(err);
      if (code === "PENDING_APPROVAL") setError("관리자 승인 대기 중입니다.");
      else if (code === "INVALID_CREDENTIALS") setError("이메일 또는 비밀번호가 올바르지 않습니다.");
      else setError(getApiErrorMessage(err, "로그인에 실패했습니다."));
    } finally {
      setLoading(false);
    }
  };

  const handleDemoLogin = async () => {
    setError("");
    setDemoLoading(true);
    try {
      const token = await demoLogin();
      setToken(token);
      navigate("/stream");
    } catch (err: unknown) {
      setError(getApiErrorMessage(err, "체험 화면을 준비하지 못했습니다."));
    } finally {
      setDemoLoading(false);
    }
  };

  return (
    <div className="auth-page">
      <div className="auth-card">
        <div className="logo auth-logo">
          <div className="logo-mark" aria-hidden="true" />
          <div>
            <div className="logo-wordmark">DeepGu</div>
            <div className="logo-sub">이상행동 감지 시스템</div>
          </div>
        </div>

        <h1 className="auth-title">로그인</h1>
        <p className="auth-sub">계정 정보를 입력해 주세요</p>

        {DEMO_ENABLED && (
          <>
            <button
              className="btn demo-entry block lg"
              type="button"
              onClick={handleDemoLogin}
              disabled={loading || demoLoading}
              aria-busy={demoLoading}
            >
              <span aria-hidden="true">▶</span>
              {demoLoading ? "체험 화면 준비 중..." : "포트폴리오 체험하기"}
            </button>
            <p className="demo-entry-help">가입 없이 실제 WebRTC 모니터링 화면을 둘러볼 수 있습니다.</p>
            <div className="auth-divider"><span>또는 계정으로 로그인</span></div>
          </>
        )}

        <form onSubmit={handleSubmit} className="form-stack">
          <div>
            <label className="label" htmlFor="login-email">이메일</label>
            <input id="login-email" className="input" type="email" placeholder="name@example.com" value={email}
              onChange={e => setEmail(e.target.value)} autoComplete="email" required autoFocus />
          </div>
          <div>
            <label className="label" htmlFor="login-password">비밀번호</label>
            <input id="login-password" className="input" type="password" placeholder="비밀번호 입력" value={password}
              onChange={e => setPassword(e.target.value)} autoComplete="current-password" required />
          </div>

          {error && (
            <div className="form-error" role="alert">
              {error}
            </div>
          )}

          <button className="btn primary block lg" type="submit" disabled={loading} aria-busy={loading}>
            {loading ? "로그인 중..." : "로그인"}
          </button>
        </form>

        <div className="auth-foot">
          계정이 없으신가요? <Link to="/signup">회원가입</Link>
        </div>
      </div>
    </div>
  );
};

export default LoginPage;
