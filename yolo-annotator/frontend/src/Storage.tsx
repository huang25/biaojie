import { useCallback, useEffect, useState } from "react";
import { Alert, App as AntApp, Button, Form, Input, Modal, Select, Switch, Table, Tag } from "antd";
import { Pencil, Plus, RefreshCw, ShieldCheck } from "lucide-react";
import { api, errorText, post } from "./api";
import type { Project, ProjectStorages, StorageConfig } from "./types";
import { IconButton } from "./ui";

export function StorageSelect({ projectId, value, onChange, disabled = false, onReady }: {
  projectId: number; value?: number; onChange: (id: number | undefined) => void; disabled?: boolean;
  onReady?: (ready: boolean) => void;
}) {
  const [data, setData] = useState<ProjectStorages>({ items: [], default_storage_id: null });
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    let active = true;
    setLoading(true); setError(""); onReady?.(false);
    api<ProjectStorages>(`/projects/${projectId}/storages`).then(result => {
      if (!active) return;
      setData(result);
      const selected = value && result.items.some(s => s.id === value) ? value : result.default_storage_id;
      onChange(selected ?? undefined); onReady?.(!!selected && result.items.some(s => s.id === selected));
    }).catch(e => { if (active) setError(errorText(e)); }).finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  // Selection is resolved on admission refresh, not on every user selection.
  }, [projectId, revision]);
  return <div className="storage-select">
    <label>对象存储</label>
    <div className="button-group"><Select aria-label="对象存储" value={value} loading={loading} disabled={disabled || loading || !!error}
      placeholder="选择对象存储" onChange={id => { onChange(id); onReady?.(true); }} style={{ flex: 1, minWidth: 0 }}
      options={data.items.map(s => ({ value: s.id, label: `${s.name}${s.id === data.default_storage_id ? "（默认）" : ""} · ${s.bucket}` }))} />
      <IconButton title="刷新可用存储" disabled={disabled} onClick={() => setRevision(v => v + 1)}><RefreshCw size={15} /></IconButton></div>
    {error && <Alert type="error" showIcon title={error} />}
    {!loading && !error && !data.items.length && <Alert type="warning" showIcon title="暂无已授权存储，请联系管理员配置项目存储" />}
  </div>;
}

export function ProjectStorageSettings({ projectId, canManage, onRefresh }: { projectId: number; canManage: boolean; onRefresh: () => void }) {
  const { message } = AntApp.useApp();
  const [selected, setSelected] = useState<number>();
  const [ready, setReady] = useState(false);
  const [busy, setBusy] = useState(false);
  return <section className="settings-section">
    <div className="section-toolbar"><h2>默认对象存储</h2></div>
    <StorageSelect key={projectId} projectId={projectId} value={selected} onChange={setSelected} disabled={!canManage || busy} onReady={setReady} />
    {canManage && <Button disabled={!ready} loading={busy} icon={<ShieldCheck size={15} />} onClick={async () => {
      setBusy(true);
      try {
        await api(`/projects/${projectId}/default-storage`, { method: "PUT", body: JSON.stringify({ storage_id: selected }) });
        message.success("默认存储已更新"); onRefresh();
      } catch (e) { message.error(errorText(e)); } finally { setBusy(false); }
    }}>保存默认存储</Button>}
  </section>;
}

type StorageTest = Record<string, { ok: boolean; detail: string }>;
export function StorageManagement() {
  const { message } = AntApp.useApp();
  const [items, setItems] = useState<StorageConfig[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [editing, setEditing] = useState<StorageConfig | "new" | null>(null);
  const [grant, setGrant] = useState<StorageConfig | null>(null);
  const [projectIds, setProjectIds] = useState<number[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [testing, setTesting] = useState<number>();
  const [testResult, setTestResult] = useState<{ name: string; result: StorageTest } | null>(null);
  const [form] = Form.useForm();
  const load = useCallback(async () => {
    setError("");
    try {
      const [storages, allProjects] = await Promise.all([api<StorageConfig[]>("/storage-configs"), api<Project[]>("/projects")]);
      setItems(storages); setProjects(allProjects);
    } catch (e) { setError(errorText(e)); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  const edit = (storage: StorageConfig | "new") => {
    form.resetFields();
    form.setFieldsValue(storage === "new" ? { enabled: true, allowed_prefix: "", region: "" } : { ...storage, access_key: "", secret_key: "" });
    setEditing(storage);
  };
  return <>
    <div className="page-heading"><div><div className="eyebrow">STORAGE</div><h1>对象存储</h1><p>管理存储连接与项目授权。</p></div>
      <Button type="primary" icon={<Plus size={16} />} onClick={() => edit("new")}>新增存储</Button></div>
    {error && <Alert type="error" showIcon title={error} action={<Button onClick={() => void load()}>重试</Button>} />}
    <div className="table-surface"><Table<StorageConfig> rowKey="id" dataSource={items} pagination={{ pageSize: 20 }} columns={[
      { title: "名称 / 存储桶", render: (_, s) => <div className="storage-identity"><strong>{s.name}</strong><span>{s.bucket}</span></div> },
      { title: "服务地址", dataIndex: "endpoint", ellipsis: true },
      { title: "目录前缀", dataIndex: "allowed_prefix", render: v => v || "/" },
      { title: "授权项目", render: (_, s) => s.project_ids.length },
      { title: "状态", render: (_, s) => <Tag color={s.enabled ? "green" : "default"}>{s.enabled ? "启用" : "停用"}</Tag> },
      { title: "操作", width: 260, render: (_, s) => <div className="button-group">
        <IconButton title={`编辑 ${s.name}`} onClick={() => edit(s)}><Pencil size={15} /></IconButton>
        <Button size="small" onClick={() => { setGrant(s); setProjectIds(s.project_ids); }}>项目授权</Button>
        <Button size="small" loading={testing === s.id} disabled={testing !== undefined} onClick={async () => {
          setTesting(s.id);
          try { setTestResult({ name: s.name, result: await post<StorageTest>(`/storage-configs/${s.id}/test`) }); }
          catch (e) { message.error(errorText(e)); } finally { setTesting(undefined); }
        }}>连接测试</Button></div> },
    ]} /></div>
    <Modal title={editing === "new" ? "新增对象存储" : "编辑对象存储"} open={!!editing} onCancel={() => { setEditing(null); form.resetFields(); }}
      okText="保存" cancelText="取消" confirmLoading={busy} onOk={() => form.submit()} destroyOnHidden>
      <Form form={form} layout="vertical" onFinish={async values => {
        setBusy(true);
        try {
          await api(`/storage-configs${editing === "new" ? "" : `/${(editing as StorageConfig).id}`}`, {
            method: editing === "new" ? "POST" : "PATCH", body: JSON.stringify(values),
          });
          setEditing(null); form.resetFields(); await load(); message.success("存储配置已保存");
        } catch (e) { message.error(errorText(e)); } finally { setBusy(false); }
      }}>
        <Form.Item label="名称" name="name" rules={[{ required: true, whitespace: true }]}><Input maxLength={100} /></Form.Item>
        <Form.Item label="服务地址" name="endpoint" rules={[{ required: true, whitespace: true }]}><Input placeholder="https://s3.example.com" /></Form.Item>
        <div className="form-columns"><Form.Item label="存储桶" name="bucket" rules={[{ required: true, whitespace: true }]}><Input /></Form.Item>
          <Form.Item label="区域" name="region"><Input /></Form.Item></div>
        <Form.Item label="允许的目录前缀" name="allowed_prefix"><Input /></Form.Item>
        <Form.Item label={editing === "new" ? "Access Key" : "Access Key（留空保留）"} name="access_key" rules={[{ required: editing === "new" }]}><Input.Password autoComplete="new-password" /></Form.Item>
        <Form.Item label={editing === "new" ? "Secret Key" : "Secret Key（留空保留）"} name="secret_key" rules={[{ required: editing === "new" }]}><Input.Password autoComplete="new-password" /></Form.Item>
        <Form.Item label="启用" name="enabled" valuePropName="checked"><Switch /></Form.Item>
      </Form>
    </Modal>
    <Modal title={`项目授权 · ${grant?.name || ""}`} open={!!grant} confirmLoading={busy} okText="保存授权" cancelText="取消" onCancel={() => setGrant(null)} onOk={async () => {
      if (!grant) return;
      setBusy(true);
      try {
        await api(`/storage-configs/${grant.id}/projects`, { method: "PUT", body: JSON.stringify({ project_ids: projectIds }) });
        setGrant(null); await load();
      } catch (e) { message.error(errorText(e)); } finally { setBusy(false); }
    }}><Select aria-label="授权项目" mode="multiple" value={projectIds} onChange={setProjectIds} style={{ width: "100%" }} optionFilterProp="label"
      options={projects.map(p => ({ value: p.id, label: p.name }))} /></Modal>
    <Modal title={`连接测试 · ${testResult?.name || ""}`} open={!!testResult} onCancel={() => setTestResult(null)} footer={<Button onClick={() => setTestResult(null)}>关闭</Button>}>
      {testResult && Object.entries(testResult.result).map(([key, result]) => <Alert key={key} type={result.ok ? "success" : "error"} showIcon
        title={`${({ list: "列举", read: "读取", write: "写入", cleanup: "清理" } as Record<string, string>)[key] || key}：${result.ok ? "通过" : "失败"}`} description={result.detail} />)}
    </Modal>
  </>;
}
