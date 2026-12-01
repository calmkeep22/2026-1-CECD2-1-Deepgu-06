import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { getCameras } from "../api/camera";
import { getUsers } from "../api/user";
import type { Camera } from "../api/camera";
import type { User } from "../api/user";
import Layout from "../components/Layout";

const AdminDashboardPage = () => {
  const navigate = useNavigate();
  const [cameras, setCameras] = useState<Camera[]>([]);
  const [users, setUsers] = useState<User[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    Promise.all([getCameras(), getUsers()])
      .then(([c, u]) => { setCameras(c); setUsers(u); })
      .catch(console.error)
      .finally(() => setLoading(false));
  }, []);

  const runningCams = cameras.filter(c => c.status === "RUNNING").length;
  const pendingUsers = users.filter(u => u.status === "PENDING").length;
  const activeUsers = users.filter(u => u.status === "ACTIVE").length;

  const stats = [
    { label: "전체 카메라", value: cameras.length, sub: `${runningCams}개 스트리밍 중`, color: "var(--primary)", path: "/cameras" },
    { label: "전체 사용자", value: users.length, sub: `${activeUsers}명 활성`, color: "var(--ok)", path: "/users" },
    { label: "승인 대기", value: pendingUsers, sub: "신규 가입 요청", color: pendingUsers > 0 ? "var(--danger-ink)" : "var(--ink-3)", path: "/users" },
  ];

  return (
    <Layout title="관리자 대시보드" subtitle="시스템 현황 요약">
      {/* Stat cards */}
      <div className="stats-grid">
        {stats.map(s => (
          <button key={s.label} type="button" className="card stat-card" onClick={() => navigate(s.path)}>
            <div className="stat-value" style={{ color: s.color }}>{loading ? "—" : s.value}</div>
            <div className="stat-label">{s.label}</div>
            <div className="stat-sub">{s.sub}</div>
          </button>
        ))}
      </div>

      <div className="dashboard-grid">
        {/* Camera status */}
        <div className="card">
          <div className="panel-header">
            <span className="panel-title">카메라 현황</span>
            <button className="btn sm ghost" onClick={() => navigate("/cameras")}>전체 보기</button>
          </div>
          {loading ? (
            <div className="loading-state" role="status">카메라 현황을 불러오는 중...</div>
          ) : (
            <div>
              {cameras.slice(0, 5).map(cam => (
                <div key={cam.cameraId} style={{ display: "flex", alignItems: "center", gap: 10, padding: "10px 16px", borderBottom: "1px solid var(--line-soft)" }}>
                  <span className={`dot ${cam.status === "RUNNING" ? "green" : cam.status === "FAILED" ? "red" : ""}`} />
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ fontSize: 13, fontWeight: 600, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{cam.name}</div>
                    <div style={{ fontSize: 11, color: "var(--ink-3)" }}>{cam.location}</div>
                  </div>
                  <span className={`chip ${cam.status === "RUNNING" ? "ok" : cam.status === "FAILED" ? "danger" : ""}`} style={{ fontSize: 11 }}>
                    {cam.status === "RUNNING" ? "스트리밍" : cam.status === "STARTING" ? "시작 중" : cam.status === "FAILED" ? "오류" : "정지"}
                  </span>
                </div>
              ))}
              {cameras.length === 0 && (
                <div className="empty-state">등록된 카메라가 없습니다</div>
              )}
            </div>
          )}
        </div>

        {/* Users */}
        <div className="card">
          <div className="panel-header">
            <span className="panel-title">사용자 현황</span>
            <button className="btn sm ghost" onClick={() => navigate("/users")}>전체 보기</button>
          </div>
          {loading ? (
            <div className="loading-state" role="status">사용자 현황을 불러오는 중...</div>
          ) : (
            <div>
              {users.slice(0, 5).map(user => (
                <div key={user.id} style={{ display: "flex", alignItems: "center", gap: 10, padding: "10px 16px", borderBottom: "1px solid var(--line-soft)" }}>
                  <div className="avatar" style={{ width: 28, height: 28, fontSize: 10 }}>{user.name[0]}</div>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ fontSize: 13, fontWeight: 600, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{user.name}</div>
                    <div style={{ fontSize: 11, color: "var(--ink-3)", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{user.email}</div>
                  </div>
                  <span className={`chip dot ${user.status === "ACTIVE" ? "ok" : user.status === "PENDING" ? "primary" : ""}`} style={{ fontSize: 11 }}>
                    {user.status === "ACTIVE" ? "활성" : user.status === "PENDING" ? "대기" : "비활성"}
                  </span>
                </div>
              ))}
              {users.length === 0 && (
                <div className="empty-state">등록된 사용자가 없습니다</div>
              )}
            </div>
          )}
        </div>
      </div>
    </Layout>
  );
};

export default AdminDashboardPage;
