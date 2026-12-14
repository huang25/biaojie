import { useCallback, useEffect, useRef, useState } from "react";
import { Alert, App, Button, Descriptions, Form, Input, Modal, Progress, Space, Table, Tag, Typography } from "antd";
import { ArrowDownToLine, Eye, KeyRound, Power, RefreshCw, RotateCcw, Rocket, ShieldCheck, Trash2 } from "lucide-react";
import { api, dateText, errorText, post } from "./api";
import { IconButton } from "./ui";

interface Version {
  id: number; training_run_id: number; imgsz: number; sha256: string; created_at: string; activated_at: string | null;
  classes: { class_id: number; train_id: number; name: string }[];
}
interface Versions {
  items: Version[]; active_version_id: number | null; pending_version_id: number | null;
  error: string | null; gateway_origin: string | null;
}
interface InferenceKey { id: number; name: string; created_at: string; revoked_at: string | null }
interface InferenceJob {
  id: string; version_id: number; status: "queued" | "running" | "completed" | "failed" | "expired";
  total: number; processed: number; failed: number; created_at: string; expires_at: string | null;
  result_available: boolean; error: string;
}
interface JobDetail extends InferenceJob { errors: { index: number; filename: string; message: string }[] }
interface Policy { domains: string[]; cidrs: string[] }
const jobStatus = {
  queued: ["排队中", "default"], running: ["运行中", "processing"], completed: ["已完成", "success"],
  failed: ["失败", "error"], expired: ["已过期", "default"],
};
const pageSize = 20;
const policyPath = "/inference-url-policy";
const entries = (value: string) => value.split(/\r?\n/).map(line => line.trim()).filter(Boolean);

export function ModelService({ projectId, canManage, isAdmin }: { projectId: number; canManage: boolean; isAdmin: boolean }) {
  const base = `/projects/${projectId}`;
  const { message, modal } = App.useApp();
  const [versions, setVersions] = useState<Versions>();
  const [keys, setKeys] = useState<InferenceKey[]>();
  const [jobs, setJobs] = useState<{ items: InferenceJob[]; total: number }>();
  const [page, setPage] = useState(1);
  const [error, setError] = useState("");
  const [creating, setCreating] = useState(false);
  const [secret, setSecret] = useState("");
  const [busy, setBusy] = useState(false);
  const [detail, setDetail] = useState<InferenceJob>();
  const [detailData, setDetailData] = useState<JobDetail>();
  const [detailError, setDetailError] = useState("");
  const [editingPolicy, setEditingPolicy] = useState(false);
  const [policyReady, setPolicyReady] = useState(false);
  const [policyError, setPolicyError] = useState("");
  const [nameForm] = Form.useForm<{ name: string }>();
  const [policyForm] = Form.useForm<{ domains: string; cidrs: string }>();
  const request = useRef(0);

  const refresh = useCallback(async () => {
    const sequence = ++request.current;
    const results = await Promise.allSettled([
      api<Versions>(`${base}/model-versions`),
      canManage ? api<{ items: InferenceKey[] }>(`${base}/inference-keys`) : Promise.resolve({ items: [] }),
      api<{ items: InferenceJob[]; total: number }>(`${base}/inference-jobs?page=${page}`),
    ] as const);
    if (request.current !== sequence) return;
    const [models, keyList, jobList] = results;
    if (models.status === "fulfilled") setVersions(models.value);
    if (keyList.status === "fulfilled") setKeys(keyList.value.items);
    if (jobList.status === "fulfilled") setJobs(jobList.value);
    setError(results.flatMap(item => item.status === "rejected" ? [errorText(item.reason)] : []).join("；"));
  }, [base, canManage, page]);
  useEffect(() => {
    void refresh();
    const timer = setInterval(() => void refresh(), 5000);
    return () => { clearInterval(timer); request.current++; };
  }, [refresh]);

  const detailId = detail?.id;
  useEffect(() => {
    if (!detailId) return;
    let active = true;
    const load = async () => {
      try {
        const result = await api<JobDetail>(`${base}/inference-jobs/${encodeURIComponent(detailId)}`);
        if (active) { setDetailData(result); setDetailError(""); }
      } catch (e) {
        if (active) setDetailError(errorText(e));
      }
    };
    void load();
    const timer = setInterval(() => void load(), 5000);
    return () => { active = false; clearInterval(timer); };
  }, [base, detailId]);

  function confirm(title: string, label: string, action: () => Promise<unknown>, danger = false) {
    modal.confirm({
      title, okText: label, cancelText: "取消", okButtonProps: { danger },
      onOk: async () => {
        try { await action(); void refresh(); }
        catch (e) { message.error(errorText(e)); }
      },
    });
  }

  async function createKey() {
    const { name } = await nameForm.validateFields().catch(() => ({ name: "" }));
    if (!name.trim()) return;
    setBusy(true);
    try {
      const result = await post<InferenceKey & { key: string }>(`${base}/inference-keys`, { name: name.trim() });
      setCreating(false);
      setSecret(result.key);
      void refresh();
    } catch (e) { message.error(errorText(e)); }
    finally { setBusy(false); }
  }

  function openPolicy() {
    setPolicyReady(false);
    setPolicyError("");
    setEditingPolicy(true);
    void api<Policy>(policyPath).then(policy => {
      policyForm.setFieldsValue({ domains: policy.domains.join("\n"), cidrs: policy.cidrs.join("\n") });
      setPolicyReady(true);
    }).catch(e => setPolicyError(errorText(e)));
  }
  async function savePolicy() {
    const fields = policyForm.getFieldsValue();
    setBusy(true);
    try {
      await api(policyPath, { method: "PUT", body: JSON.stringify({ domains: entries(fields.domains ?? ""), cidrs: entries(fields.cidrs ?? "") }) });
      setEditingPolicy(false);
      message.success("URL 访问策略已保存");
    } catch (e) { setPolicyError(errorText(e)); }
    finally { setBusy(false); }
  }

  const activeVersion = versions?.active_version_id;
  const pendingVersion = versions?.pending_version_id;
  const shownJob = detailData ?? detail;
  const projectEndpoint = `/v1/projects/${projectId}`;
  return <div className="model-service">
    {error && <Alert showIcon type="error" title={error} action={<IconButton title="重试" onClick={() => void refresh()}><RefreshCw size={16} /></IconButton>} />}
    <section aria-labelledby="model-versions-title">
      <div className="model-service-heading">
        <Space wrap><h2 id="model-versions-title">模型版本</h2>
          {versions && <Tag color={activeVersion != null ? "success" : undefined}>{activeVersion != null ? `运行中 · #${activeVersion}` : "未运行"}</Tag>}
          {pendingVersion != null && <Tag color="processing">{`加载中 · #${pendingVersion}`}</Tag>}
        </Space>
        <Space wrap>
          {isAdmin && <Button icon={<ShieldCheck size={16} />} onClick={openPolicy}>URL 访问策略</Button>}
          {canManage && (activeVersion != null || pendingVersion != null) && <Button danger icon={<Power size={16} />}
            onClick={() => confirm("停止模型服务？", "确认停止", () => post(`${base}/model-service/disable`), true)}>停止服务</Button>}
          <IconButton title="刷新模型服务" onClick={() => void refresh()}><RefreshCw size={16} /></IconButton>
        </Space>
      </div>
      {versions?.error && <Alert showIcon type="error" title="模型加载失败" description={versions.error} />}
      <Table<Version> size="small" rowKey="id" loading={!versions && !error} dataSource={versions?.items ?? []}
        scroll={{ x: 730 }} pagination={false} locale={{ emptyText: "暂无可用模型版本" }} columns={[
          { title: "版本", width: 90, render: (_, v) => <strong>#{v.id}</strong> },
          { title: "训练任务", width: 100, render: (_, v) => `#${v.training_run_id}` },
          { title: "输入尺寸", width: 100, render: (_, v) => `${v.imgsz} × ${v.imgsz}` },
          { title: "类别", ellipsis: true, render: (_, v) => v.classes.map(c => c.name).join("、") },
          { title: "SHA-256", width: 130, render: (_, v) => <Typography.Text code title={v.sha256}>{v.sha256.slice(0, 12)}</Typography.Text> },
          { title: "创建时间", width: 125, dataIndex: "created_at", render: dateText },
          { title: "状态 / 操作", width: 135, render: (_, v) => {
            if (v.id === activeVersion) return <Tag color="success">使用中</Tag>;
            if (v.id === pendingVersion) return <Tag color="processing">加载中</Tag>;
            if (!canManage) return <Tag>可发布</Tag>;
            const label = activeVersion == null ? "发布" : v.activated_at ? "回滚" : "切换";
            return <Button size="small" icon={label === "回滚" ? <RotateCcw size={14} /> : <Rocket size={14} />}
              aria-label={`${label}至版本 #${v.id}`} disabled={pendingVersion != null}
              onClick={() => confirm(`${label}至模型版本 #${v.id}？`, `确认${label}`, () => post(`${base}/model-versions/${v.id}/publish`))}>{label}</Button>;
          } },
        ]} />
    </section>

    <section aria-labelledby="gateway-title">
      <div className="model-service-heading"><h2 id="gateway-title">推理网关</h2></div>
      <Descriptions size="small" column={1} items={[
        { key: "origin", label: "网关地址", children: versions?.gateway_origin ? <Typography.Text copyable>{versions.gateway_origin}</Typography.Text> : "未配置" },
        { key: "auth", label: "认证", children: <code>X-API-Key: &lt;API_KEY&gt;</code> },
        { key: "single", label: "单张推理", children: <code>POST {projectEndpoint}/infer · image / image_url</code> },
        { key: "batch", label: "批量推理", children: <code>POST {projectEndpoint}/infer-jobs · images / image_urls</code> },
        { key: "status", label: "任务状态", children: <code>GET /v1/infer-jobs/{"{id}"}</code> },
        { key: "result", label: "任务结果", children: <code>GET /v1/infer-jobs/{"{id}"}/result</code> },
      ]} />
    </section>

    {canManage && <section aria-labelledby="inference-keys-title">
      <div className="model-service-heading"><h2 id="inference-keys-title">项目密钥</h2>
        <Button icon={<KeyRound size={16} />} onClick={() => { nameForm.resetFields(); setCreating(true); }}>新建密钥</Button>
      </div>
      <Table<InferenceKey> size="small" rowKey="id" loading={!keys && !error} dataSource={keys ?? []}
        scroll={{ x: 530 }} pagination={false} locale={{ emptyText: "暂无项目密钥" }} columns={[
          { title: "名称", dataIndex: "name", ellipsis: true },
          { title: "创建时间", width: 125, dataIndex: "created_at", render: dateText },
          { title: "状态", width: 110, render: (_, k) => k.revoked_at ? <Tag title={dateText(k.revoked_at)}>已撤销</Tag> : <Tag color="success">有效</Tag> },
          { title: "操作", width: 120, render: (_, k) => !k.revoked_at && <Space>
            <IconButton title={`轮换 ${k.name}`} onClick={() => confirm(`轮换密钥「${k.name}」？原密钥将失效。`, "确认轮换", async () => {
              const result = await post<InferenceKey & { key: string }>(`${base}/inference-keys/${k.id}/rotate`);
              setSecret(result.key);
            })}><RotateCcw size={15} /></IconButton>
            <IconButton title={`撤销 ${k.name}`} onClick={() => confirm(`撤销密钥「${k.name}」？`, "确认撤销",
              () => api(`${base}/inference-keys/${k.id}`, { method: "DELETE" }), true)}><Trash2 size={15} /></IconButton>
          </Space> },
        ]} />
    </section>}

    <section aria-labelledby="inference-jobs-title">
      <div className="model-service-heading"><h2 id="inference-jobs-title">推理任务</h2></div>
      <Table<InferenceJob> size="small" rowKey="id" loading={!jobs && !error} dataSource={jobs?.items ?? []}
        scroll={{ x: 690 }} locale={{ emptyText: "暂无推理任务" }} pagination={{ current: page, total: jobs?.total ?? 0, pageSize, onChange: setPage, hideOnSinglePage: true, showSizeChanger: false }} columns={[
          { title: "任务", dataIndex: "id", ellipsis: true },
          { title: "版本", width: 80, render: (_, j) => `#${j.version_id}` },
          { title: "状态", width: 105, render: (_, j) => <Tag color={jobStatus[j.status][1]}>{jobStatus[j.status][0]}</Tag> },
          { title: "进度", width: 150, render: (_, j) => <div aria-label={`进度 ${j.processed}/${j.total}`}>
            <Progress percent={j.total ? Math.round(j.processed * 100 / j.total) : 0} showInfo={false} size="small" />
            <small>{j.processed}/{j.total}{j.failed > 0 ? ` · 失败 ${j.failed}` : ""}</small>
          </div> },
          { title: "创建时间", width: 125, dataIndex: "created_at", render: dateText },
          { title: "操作", width: 74, render: (_, j) => <IconButton title={`查看任务 ${j.id}`} onClick={() => {
            setDetail(j); setDetailData(undefined); setDetailError("");
          }}><Eye size={16} /></IconButton> },
        ]} />
    </section>

    <Modal title="新建项目密钥" open={creating} onOk={() => void createKey()} okText="创建密钥" cancelText="取消"
      onCancel={() => { if (!busy) setCreating(false); }} confirmLoading={busy} forceRender>
      <Form form={nameForm} layout="vertical" onFinish={() => void createKey()}>
        <Form.Item label="密钥名称" name="name" rules={[{ required: true, whitespace: true, message: "请输入密钥名称" }]}>
          <Input maxLength={100} />
        </Form.Item>
      </Form>
    </Modal>
    <Modal title="项目密钥" open={secret !== ""} destroyOnHidden onCancel={() => setSecret("")}
      footer={<Button type="primary" onClick={() => setSecret("")}>关闭密钥</Button>}>
      {secret && <Space orientation="vertical" style={{ width: "100%" }}>
        <Alert showIcon type="warning" title="此密钥仅显示一次" />
        <Typography.Text className="model-service-secret" copyable code>{secret}</Typography.Text>
      </Space>}
    </Modal>
    <Modal title="推理任务详情" open={!!detail} onCancel={() => setDetail(undefined)} footer={[
      shownJob?.result_available && detail ? <Button key="download" icon={<ArrowDownToLine size={16} />}
        href={`/api${base}/inference-jobs/${encodeURIComponent(detail.id)}/result`}>下载 ZIP</Button> : null,
      <Button key="close" onClick={() => setDetail(undefined)}>关闭</Button>,
    ]}>
      {shownJob && <Descriptions size="small" column={1} items={[
        { key: "id", label: "任务", children: shownJob.id },
        { key: "version", label: "模型版本", children: `#${shownJob.version_id}` },
        { key: "status", label: "状态", children: jobStatus[shownJob.status][0] },
        { key: "progress", label: "处理进度", children: `${shownJob.processed}/${shownJob.total} · 失败 ${shownJob.failed}` },
        { key: "expires", label: "过期时间", children: dateText(shownJob.expires_at) },
      ]} />}
      {detailError && <Alert showIcon type="error" title={detailError} />}
      {shownJob?.error && <Alert showIcon type="error" title={shownJob.error} />}
      <Table size="small" loading={!detailData && !detailError} dataSource={detailData?.errors ?? []}
        rowKey="index" pagination={false} locale={{ emptyText: "暂无图片错误" }} columns={[
          { title: "序号", dataIndex: "index", width: 64 },
          { title: "文件", dataIndex: "filename", className: "model-service-wrap" },
          { title: "错误", dataIndex: "message", className: "model-service-wrap" },
        ]} />
    </Modal>
    {isAdmin && <Modal title="URL 访问策略" open={editingPolicy} onCancel={() => { if (!busy) setEditingPolicy(false); }}
      onOk={() => void savePolicy()} okText="保存策略" cancelText="取消" okButtonProps={{ disabled: !policyReady }}
      confirmLoading={busy} forceRender>
      {policyError && <Alert showIcon type="error" title={policyError} action={!policyReady &&
        <IconButton title="重试读取策略" onClick={openPolicy}><RefreshCw size={14} /></IconButton>} />}
      <Form form={policyForm} layout="vertical" disabled={!policyReady}>
        <Form.Item label="精确域名" name="domains"><Input.TextArea rows={4} placeholder="images.example.com" /></Form.Item>
        <Form.Item label="CIDR 网段" name="cidrs"><Input.TextArea rows={4} placeholder="10.0.0.0/24" /></Form.Item>
      </Form>
    </Modal>}
  </div>;
}
