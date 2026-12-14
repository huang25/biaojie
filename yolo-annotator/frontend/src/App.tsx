import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { Link, Navigate, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { Alert, App as AntApp, Avatar, Button, Form, Input, Modal, Progress, Spin, Table, Tag } from "antd";
import { ArrowDownToLine, ArrowRight, Check, ChevronRight, CircleHelp, Database, FolderKanban,
  Images, LayoutGrid, LogOut, Plus, Search, ShieldCheck, Users } from "lucide-react";
import { api, dateText, errorText, post } from "./api";
import type { Project, User } from "./types";
import { Brand, EmptyState, IconButton } from "./ui";
import { ProjectPage } from "./ProjectPage";
import { Workspace } from "./Workspace";
import { StorageManagement } from "./Storage";

const AuthContext = createContext<{ user: User; logout: () => Promise<void> } | null>(null);
export function useAuth() { return useContext(AuthContext)!; }

export function App() {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  useEffect(() => {
    api<User>("/auth/me").then(setUser).catch(e => {
      if (e.status !== 401) setError("无法连接平台服务，请确认后端已启动");
    }).finally(() => setLoading(false));
    const expired = () => setUser(null);
    window.addEventListener("session-expired", expired);
    return () => window.removeEventListener("session-expired", expired);
  }, []);
  if (loading) return <div className="loading-screen"><Brand /><Spin /></div>;
  if (!user) return <Login error={error} onLogin={setUser} />;
  const logout = async () => { await post("/auth/logout"); setUser(null); };
  return <AuthContext.Provider value={{ user, logout }}>
    <Routes>
      <Route path="/projects/:projectId/annotate/:imageId" element={<Workspace />} />
      <Route element={<Shell />}>
        <Route path="/" element={<Projects />} />
        <Route path="/projects/:projectId" element={<ProjectPage />} />
        <Route path="/users" element={user.is_admin ? <Accounts /> : <Navigate to="/" replace />} />
        <Route path="/storages" element={user.is_admin ? <StorageManagement /> : <Navigate to="/" replace />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  </AuthContext.Provider>;
}

function Login({ onLogin, error: initialError }: { onLogin: (u: User) => void; error: string }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(initialError);
  return <main className="login-page">
    <div className="login-top"><Brand /><span><ShieldCheck size={15} /> 内网工作空间</span></div>
    <section className="login-form">
      <div className="login-symbol"><FocusMark /></div>
      <h1>登录工作台</h1><p>让每一张图片，都有准确的答案。</p>
      {error && <Alert type="error" showIcon title={error} />}
      <Form layout="vertical" requiredMark={false} onFinish={async (values) => {
        setBusy(true); setError("");
        try { onLogin(await post<User>("/auth/login", values)); }
        catch (e) { setError(errorText(e)); } finally { setBusy(false); }
      }}>
        <Form.Item label="用户名" name="username" rules={[{ required: true, message: "请输入用户名" }]}>
          <Input autoComplete="username" size="large" placeholder="请输入用户名" />
        </Form.Item>
        <Form.Item label="密码" name="password" rules={[{ required: true, message: "请输入密码" }]}>
          <Input.Password autoComplete="current-password" size="large" placeholder="请输入密码" />
        </Form.Item>
        <Button block type="primary" size="large" htmlType="submit" loading={busy} icon={<ArrowRight size={17} />} iconPlacement="end">登录工作台</Button>
      </Form>
      <div className="login-note"><ShieldCheck size={14} /> 账号由平台管理员分配</div>
    </section>
    <footer className="login-footer"><span>标界 · 图片标注平台</span><span>数据留在你的工作空间</span></footer>
  </main>;
}
function FocusMark() { return <LayoutGrid size={24} strokeWidth={1.6} />; }

import { Outlet } from "react-router-dom";
function Shell() {
  const { user, logout } = useAuth();
  const location = useLocation();
  const { message, modal } = AntApp.useApp();
  const [storage, setStorage] = useState("");
  useEffect(() => { api<{ storage_backend: string }>("/health").then(h => setStorage(h.storage_backend)).catch(() => setStorage("")); }, []);
  return <div className="app-shell">
    <aside className="sidebar">
      <Link to="/" aria-label="标界首页"><Brand /></Link>
      <div className="sidebar-label">团队工作台</div>
      <nav>
        <Link className={location.pathname === "/" || location.pathname.startsWith("/projects/") ? "active" : ""} to="/"><FolderKanban size={18} /><span>项目空间</span></Link>
        {user.is_admin && <Link className={location.pathname === "/users" ? "active" : ""} to="/users"><Users size={18} /><span>账号管理</span></Link>}
        {user.is_admin && <Link className={location.pathname === "/storages" ? "active" : ""} to="/storages"><Database size={18} /><span>对象存储</span></Link>}
      </nav>
      <div className="sidebar-bottom">
        <div className="storage-label"><Database size={16} /><div><strong>{storage === "s3" ? "天翼云对象存储" : storage === "local" ? "本地开发存储" : "存储状态未知"}</strong>
          <span><i className={storage ? "online-dot" : "offline-dot"} />{storage ? "服务已连接" : "等待服务连接"}</span></div></div>
        <div className="sidebar-account"><Avatar size={33} style={{ background: "#e4ece9", color: "#286f5c" }}>{(user.display_name || user.username).slice(0, 1)}</Avatar>
          <div><strong>{user.display_name || user.username}</strong><span>{user.is_admin ? "平台管理员" : "团队成员"}</span></div>
          <IconButton title="退出登录" onClick={() => modal.confirm({ title: "退出登录？", okText: "退出登录", cancelText: "取消",
            onOk: () => logout().catch(e => message.error(errorText(e))) })}><LogOut size={16} /></IconButton>
        </div>
      </div>
    </aside>
    <div className="main-column"><header className="topbar">
      <div><span>工作空间</span><ChevronRight size={13} /><strong>{location.pathname === "/users" ? "账号管理" : location.pathname === "/storages" ? "对象存储" : "项目空间"}</strong></div>
      <span className="topbar-tag"><ShieldCheck size={14} />内网部署</span>
    </header><main className="page-content"><Outlet /></main></div>
  </div>;
}

function Projects() {
  const [projects, setProjects] = useState<Project[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const [createOpen, setCreateOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [form] = Form.useForm();
  const navigate = useNavigate();
  const load = useCallback(() => {
    setLoading(true); setError("");
    api<Project[]>("/projects").then(setProjects).catch(e => setError(errorText(e))).finally(() => setLoading(false));
  }, []);
  useEffect(load, [load]);
  const total = projects.reduce((s, p) => s + p.total, 0);
  const completed = projects.reduce((s, p) => s + p.completed, 0);
  const draft = projects.reduce((s, p) => s + p.draft, 0);
  return <>
    <div className="page-heading"><div><div className="eyebrow">WORKSPACE</div><h1>项目空间</h1><p>管理数据集，让标注工作有序推进。</p></div>
      <Button type="primary" icon={<Plus size={17} />} onClick={() => setCreateOpen(true)}>新建项目</Button></div>
    {error && <Alert type="error" showIcon title={error} action={<Button size="small" onClick={load}>重试</Button>} />}
    <div className="metric-strip">
      <Metric label="全部项目" value={projects.length} icon={<FolderKanban size={20} />} color="green" />
      <Metric label="图片总数" value={total} icon={<Images size={20} />} color="blue" />
      <Metric label="已完成标注" value={completed} icon={<Check size={20} />} color="green" />
      <Metric label="标注进行中" value={draft} icon={<LayoutGrid size={20} />} color="orange" />
    </div>
    <div className="section-toolbar"><h2>我的项目 <span>{projects.length}</span></h2>
      <Input aria-label="搜索项目" prefix={<Search size={16} />} placeholder="搜索项目名称" value={query} onChange={e => setQuery(e.target.value)} allowClear style={{ width: 250 }} /></div>
    <div className="table-surface"><Table<Project> rowKey="id" loading={loading} pagination={false} size="middle"
      dataSource={projects.filter(p => p.name.toLowerCase().includes(query.toLowerCase()))}
      onRow={p => ({ onClick: () => navigate(`/projects/${p.id}`), className: "project-row" })}
      locale={{ emptyText: <EmptyState title={query ? "没有匹配的项目" : "创建你的第一个标注项目"} description={query ? "试试其他项目名称" : "一个项目，一组图片，一套清晰的标注类别。"}
        action={!query && <Button type="primary" icon={<Plus size={16} />} onClick={() => setCreateOpen(true)}>新建项目</Button>} /> }}
      columns={[
        { title: "项目名称", dataIndex: "name", render: (_, p) => <div className="project-name"><div className="project-icon"><FolderKanban size={22} strokeWidth={1.6} /></div>
          <div><strong>{p.name}</strong><span>{p.description || "暂无项目描述"}</span></div></div> },
        { title: "标注类型", width: 130, render: () => <Tag bordered={false} className="neutral-tag">目标检测</Tag> },
        { title: "图片", width: 95, render: (_, p) => <span className="number">{p.total.toLocaleString()}</span> },
        { title: "标注进度", width: 190, render: (_, p) => <div className="table-progress"><span>{p.completed} <em>/ {p.total}</em></span>
          <Progress percent={p.total ? Math.round(p.completed / p.total * 100) : 0} size="small" showInfo={false} strokeColor="#229276" /></div> },
        { title: "创建时间", width: 140, render: (_, p) => <span className="muted">{dateText(p.created_at)}</span> },
        { title: "", width: 46, render: () => <ArrowRight size={17} color="#8d979f" /> },
      ]} /></div>
    <div className="page-footnote"><ShieldCheck size={14} /> 项目数据仅对项目成员及管理员可见<span>{completed.toLocaleString()} 张图片已就绪</span></div>
    <Modal title="新建项目" open={createOpen} onCancel={() => setCreateOpen(false)} okText="创建项目" cancelText="取消" confirmLoading={creating} onOk={() => form.submit()} destroyOnHidden>
      <Form form={form} layout="vertical" preserve={false} onFinish={async values => {
        setCreating(true);
        try { const p = await post<Project>("/projects", values); setCreateOpen(false); navigate(`/projects/${p.id}`); }
        catch (e) { setError(errorText(e)); } finally { setCreating(false); }
      }}>
        <Form.Item label="项目名称" name="name" rules={[{ required: true, whitespace: true, message: "请输入项目名称" }, { max: 100 }]}><Input placeholder="例如：车间设备目标检测" maxLength={100} /></Form.Item>
        <Form.Item label="项目描述" name="description" initialValue=""><Input.TextArea rows={3} placeholder="数据集的内容与用途" maxLength={1000} /></Form.Item>
        <div className="form-summary"><span>标注类型</span><Tag>矩形框 · YOLO</Tag></div>
      </Form>
    </Modal>
  </>;
}
export function Metric({ label, value, icon, color }: { label: string; value: number; icon: React.ReactNode; color: string }) {
  return <div className="metric"><div className={`metric-icon ${color}`}>{icon}</div><div><span>{label}</span><strong>{value.toLocaleString()}</strong></div></div>;
}

function Accounts() {
  const { message } = AntApp.useApp();
  const [users, setUsers] = useState<User[]>([]);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [form] = Form.useForm();
  const load = () => api<User[]>("/users").then(setUsers).catch(e => setError(errorText(e)));
  useEffect(() => { void load(); }, []);
  return <>
    <div className="page-heading"><div><div className="eyebrow">TEAM</div><h1>账号管理</h1><p>为团队成员创建登录账号。</p></div>
      <Button type="primary" icon={<Plus size={16} />} onClick={() => setOpen(true)}>创建账号</Button></div>
    {error && <Alert type="error" title={error} closable onClose={() => setError("")} />}
    <div className="table-surface"><Table dataSource={users} rowKey="id" pagination={{ pageSize: 20 }} columns={[
      { title: "姓名", dataIndex: "display_name", render: (v, u) => <div className="inline-person"><Avatar size={30}>{v?.[0] || u.username[0]}</Avatar>{v || u.username}</div> },
      { title: "用户名", dataIndex: "username" },
      { title: "角色", dataIndex: "is_admin", render: v => <Tag bordered={false} color={v ? "green" : "default"}>{v ? "管理员" : "团队成员"}</Tag> },
    ]} /></div>
    <Modal title="创建账号" open={open} okText="创建账号" cancelText="取消" onCancel={() => setOpen(false)} onOk={() => form.submit()} confirmLoading={busy} destroyOnHidden>
      <Form form={form} layout="vertical" preserve={false} onFinish={async values => {
        setBusy(true);
        try { await post("/users", { ...values, is_admin: false }); setOpen(false); await load(); message.success("账号已创建"); }
        catch (e) { message.error(errorText(e)); } finally { setBusy(false); }
      }}>
        <Form.Item label="姓名" name="display_name" rules={[{ required: true }]}><Input maxLength={100} /></Form.Item>
        <Form.Item label="用户名" name="username" rules={[{ required: true }, { pattern: /^[a-zA-Z0-9_.-]{3,64}$/, message: "使用 3–64 位字母、数字、下划线、点或短横线" }]}><Input autoComplete="off" /></Form.Item>
        <Form.Item label="初始密码" name="password" rules={[{ required: true }, { min: 12, message: "至少 12 位字符" }]}><Input.Password autoComplete="new-password" /></Form.Item>
      </Form>
    </Modal>
  </>;
}
