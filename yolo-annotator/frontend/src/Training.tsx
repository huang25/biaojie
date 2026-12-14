import { useEffect, useState } from "react";
import { Alert, App as AntApp, Button, Form, InputNumber, Modal, Pagination, Progress, Spin, Table, Tag } from "antd";
import { ArrowDownToLine, Plus, RefreshCw, Trash2 } from "lucide-react";
import { api, dateText, elapsedText, errorText, post } from "./api";
import { useAuth } from "./App";
import { StorageSelect } from "./Storage";
import { IconButton } from "./ui";
import type { TrainingMetric, TrainingParams, TrainingRun, TrainingStatus } from "./types";

export const trainingLabels: Record<TrainingStatus, string> = {
  queued: "排队中", preparing: "准备中", running: "训练中", exporting: "导出中", completed: "已完成",
  failed: "失败", cancelled: "已取消", interrupted: "已中断", export_failed: "导出失败",
};
export function canCancelTraining(status: TrainingStatus) { return ["queued", "preparing", "running", "exporting"].includes(status); }
export function canRetryTraining(status: TrainingStatus) { return ["failed", "cancelled", "interrupted"].includes(status); }
const defaults: TrainingParams = { epochs: 100, batch: 8, imgsz: 640, train_ratio: 0.8, seed: 42 };
interface RuntimeStatus { enabled: boolean; reason: string; devices: { id: string; status: string; heartbeat_at: string | null }[] }
function RunTag({ status }: { status: TrainingStatus }) {
  return <Tag color={status === "completed" ? "green" : ["failed", "export_failed", "interrupted"].includes(status) ? "red" : canCancelTraining(status) ? "blue" : "default"}>{trainingLabels[status]}</Tag>;
}

export function Training({ projectId, canManage, completed }: { projectId: number; canManage: boolean; completed: number }) {
  const { user } = useAuth();
  const { message, modal } = AntApp.useApp();
  const [items, setItems] = useState<TrainingRun[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [runtime, setRuntime] = useState<RuntimeStatus | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [open, setOpen] = useState(false);
  const [selected, setSelected] = useState<number | null>(null);
  const [storageId, setStorageId] = useState<number>();
  const [storageReady, setStorageReady] = useState(false);
  const [busy, setBusy] = useState(false);
  const [actionId, setActionId] = useState<number>();
  const [refreshKey, setRefreshKey] = useState(0);
  const [form] = Form.useForm();
  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    setLoading(true); setError("");
    const poll = async () => {
      try {
        const [runs, status] = await Promise.all([
          api<{ items: TrainingRun[]; total: number }>(`/projects/${projectId}/training-runs?page=${page}&per_page=20`),
          api<RuntimeStatus>("/training/status"),
        ]);
        if (active) {
          if (page > 1 && !runs.items.length) { setPage(Math.max(1, Math.ceil(runs.total / 20))); return; }
          setItems(runs.items); setTotal(runs.total); setRuntime(status); setError("");
        }
      } catch (e) { if (active) setError(errorText(e)); }
      finally { if (active) { setLoading(false); timer = setTimeout(poll, 3000); } }
    };
    void poll();
    return () => { active = false; clearTimeout(timer); };
  }, [projectId, page, refreshKey]);
  const refresh = () => setRefreshKey(v => v + 1);
  const action = async (run: TrainingRun, name: string) => {
    setActionId(run.id);
    try {
      await post(`/training-runs/${run.id}/${name}`);
      if (name === "retry") setPage(1);
      refresh(); message.success(name === "cancel" ? "已请求取消" : "已提交重试");
    } catch (e) { message.error(errorText(e)); } finally { setActionId(undefined); }
  };
  return <div className="training-page">
    <div className="section-toolbar"><h2>训练队列 <span>{total}</span></h2><div className="button-group">
      <IconButton title="刷新训练队列" onClick={refresh}><RefreshCw size={16} /></IconButton>
      <Button type="primary" icon={<Plus size={16} />} disabled={!runtime?.enabled || !completed} onClick={() => { form.resetFields(); setOpen(true); }}>提交训练</Button>
    </div></div>
    {error && <Alert type="error" showIcon title={`训练状态更新失败：${error}`} action={<Button size="small" onClick={refresh}>重试</Button>} />}
    {runtime && !runtime.enabled && <Alert type="warning" showIcon title="训练服务未启用" description={runtime.reason} />}
    {runtime && <div className="device-strip">{runtime.devices.length ? runtime.devices.map(d => <span key={d.id}><strong>{d.id}</strong><Tag>{d.status}</Tag><span className="muted">{dateText(d.heartbeat_at)}</span></span>) : <span className="muted">暂无训练设备</span>}</div>}
    {!completed && <Alert type="info" showIcon title="完成图片标注后可提交训练" />}
    <div className="table-surface"><Table<TrainingRun> loading={loading} rowKey="id" dataSource={items} pagination={false} columns={[
      { title: "训练", width: 125, render: (_, r) => <Button type="link" onClick={() => setSelected(r.id)}>#{r.id} · {r.model}</Button> },
      { title: "状态", render: (_, r) => <RunTag status={r.status} /> },
      { title: "进度", width: 170, render: (_, r) => <div className="job-progress"><span>{r.epoch} / {r.params.epochs} epochs</span><Progress size="small" showInfo={false} percent={Math.min(100, r.epoch / r.params.epochs * 100)} /></div> },
      { title: "参数", render: (_, r) => <span className="mono">batch {r.params.batch} · {r.params.imgsz}px</span> },
      { title: "设备", dataIndex: "device_id", render: v => v || "—" },
      { title: "耗时", render: (_, r) => <span className="mono">{elapsedText(r.started_at, r.finished_at)}</span> },
      { title: "提交时间", render: (_, r) => dateText(r.created_at) },
      { title: "操作", width: 230, render: (_, r) => <div className="button-group">
        <Button size="small" onClick={() => setSelected(r.id)}>详情</Button>
        {(canManage || r.created_by === user.id) && <>
          {canCancelTraining(r.status) && <Button size="small" danger loading={actionId === r.id} onClick={() => modal.confirm({
            title: `取消训练 #${r.id}？`, okText: "取消训练", cancelText: "返回", okButtonProps: { danger: true }, onOk: () => action(r, "cancel"),
          })}>取消</Button>}
          {canRetryTraining(r.status) && <Button size="small" icon={<RefreshCw size={13} />} loading={actionId === r.id} onClick={() => void action(r, "retry")}>重试</Button>}
          {r.status === "export_failed" && <Button size="small" loading={actionId === r.id} onClick={() => void action(r, "retry-export")}>重试导出</Button>}
        </>}
      </div> },
    ]} /></div>
    <div className="pagination-line"><span>共 {total} 次训练</span><Pagination current={page} total={total} pageSize={20} showSizeChanger={false} onChange={setPage} hideOnSinglePage /></div>
    <Modal title="批量提交训练" open={open} width={760} onCancel={() => !busy && setOpen(false)} maskClosable={!busy} closable={!busy}
      okText="提交训练" cancelText="取消" confirmLoading={busy} okButtonProps={{ disabled: !storageReady || !runtime?.enabled }} onOk={() => form.submit()} destroyOnHidden>
      {open && <StorageSelect key={projectId} projectId={projectId} value={storageId} onChange={setStorageId} onReady={setStorageReady} disabled={busy} />}
      <Form form={form} layout="vertical" initialValues={{ runs: [{ ...defaults }] }} onFinish={async values => {
        setBusy(true);
        try {
          await post(`/projects/${projectId}/training-runs`, { runs: values.runs, storage_id: storageId });
          setOpen(false); setPage(1); refresh(); message.success("训练批次已提交");
        } catch (e) { message.error(errorText(e)); } finally { setBusy(false); }
      }}>
        <Form.List name="runs">{(fields, { add, remove }) => <>
          {fields.map((field, index) => <div className="training-params" key={field.key}>
            <div className="section-toolbar"><strong>训练 {index + 1}</strong><IconButton title={`删除训练 ${index + 1}`} disabled={fields.length === 1 || busy} onClick={() => remove(field.name)}><Trash2 size={14} /></IconButton></div>
            <div className="training-param-grid">
              {([
                ["epochs", "训练轮数", 1, 10000, 1], ["batch", "批大小", 1, 256, 1], ["imgsz", "图片尺寸", 32, 2048, 32],
                ["train_ratio", "训练集比例", 0.1, 0.9, 0.1], ["seed", "随机种子", 0, 2147483647, 1],
              ] as const).map(([name, label, min, max, step]) => <Form.Item key={name} name={[field.name, name]} label={label} preserve rules={[
                { required: true },
                ...(name === "imgsz" ? [{ validator: (_: unknown, value: number) => value % 32 === 0 ? Promise.resolve() : Promise.reject(new Error("图片尺寸须为 32 的倍数")) }] : []),
              ]}><InputNumber aria-label={`训练 ${index + 1} ${label}`} min={min} max={max} step={step} precision={name === "train_ratio" ? 2 : 0} disabled={busy} /></Form.Item>)}
            </div>
          </div>)}
          <Button icon={<Plus size={15} />} onClick={() => add({ ...defaults })} disabled={busy || fields.length >= 100}>添加训练</Button>
        </>}</Form.List>
      </Form>
    </Modal>
    {selected !== null && <TrainingDetail key={selected} id={selected} onClose={() => setSelected(null)} />}
  </div>;
}

function TrainingDetail({ id, onClose }: { id: number; onClose: () => void }) {
  const [run, setRun] = useState<TrainingRun | null>(null);
  const [metrics, setMetrics] = useState<TrainingMetric[]>([]);
  const [logs, setLogs] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    let cursor = 0;
    setLogs([]); setError("");
    const poll = async () => {
      try {
        const [detail, points, chunk] = await Promise.all([
          api<TrainingRun>(`/training-runs/${id}`), api<{ items: TrainingMetric[] }>(`/training-runs/${id}/metrics`),
          api<{ lines: string[]; next_cursor: number }>(`/training-runs/${id}/logs?cursor=${cursor}`),
        ]);
        if (active) {
          setRun(detail); setMetrics(points.items); setLogs(current => [...current, ...chunk.lines].slice(-5000));
          cursor = chunk.next_cursor; setError("");
        }
      } catch (e) { if (active) setError(errorText(e)); }
      finally { if (active) timer = setTimeout(poll, 3000); }
    };
    void poll();
    return () => { active = false; clearTimeout(timer); };
  }, [id, revision]);
  return <Modal title={`训练 #${id}`} open width={960} onCancel={onClose} footer={<Button onClick={onClose}>关闭</Button>}>
    {error && <Alert type="error" showIcon title={`详情更新失败：${error}`} action={<Button size="small" onClick={() => setRevision(v => v + 1)}>重试</Button>} />}
    {!run && !error && <Spin />}
    {run && <>
      <div className="training-summary"><RunTag status={run.status} /><span>{run.model}</span><span>数据快照 #{run.snapshot_id}</span><span>存储 #{run.storage_id}</span><span>设备 {run.device_id || "—"}</span>
        {run.source_run_id && <span>重试来源 #{run.source_run_id}</span>}</div>
      <div className="training-summary muted"><span>提交 {dateText(run.created_at)}</span><span>开始 {dateText(run.started_at)}</span><span>结束 {dateText(run.finished_at)}</span><span>耗时 {elapsedText(run.started_at, run.finished_at)}</span></div>
      {run.error && <Alert type="error" showIcon title={run.error} />}
      <div className="training-charts"><MetricChart title="损失" points={metrics} series={[["train_loss", "训练损失", "#157f66"], ["val_loss", "验证损失", "#cb7841"]]} />
        <MetricChart title="验证指标" points={metrics} series={[["precision", "Precision", "#157f66"], ["recall", "Recall", "#3e77bb"], ["map50", "mAP50", "#cb7841"], ["map5095", "mAP50-95", "#a64d67"]]} /></div>
      <h3 className="training-section-title">训练日志</h3><pre className="training-logs" aria-label="训练日志">{logs.length ? logs.join("\n") : "暂无日志"}</pre>
      <h3 className="training-section-title">产物</h3>
      {run.artifacts.length ? <div className="artifact-list">{run.artifacts.map(a => <div key={a.name}>
        <Button icon={<ArrowDownToLine size={15} />} href={`/api/training-runs/${id}/artifacts/${encodeURIComponent(a.name)}`}>{a.name}</Button>
        <span className="muted">{(a.size / 1024 / 1024).toFixed(2)} MB</span><code title={a.sha256}>SHA256 {a.sha256}</code>
      </div>)}</div> : <p className="muted">暂无可下载产物</p>}
    </>}
  </Modal>;
}

type MetricKey = Exclude<keyof TrainingMetric, "epoch">;
function MetricChart({ title, points, series }: { title: string; points: TrainingMetric[]; series: [MetricKey, string, string][] }) {
  const values = points.flatMap(p => series.map(([key]) => p[key])).filter((v): v is number => typeof v === "number" && Number.isFinite(v));
  const max = Math.max(1, ...values);
  const maxEpoch = Math.max(1, ...points.map(p => p.epoch));
  return <figure className="metric-chart"><figcaption>{title}</figcaption>
    {values.length ? <svg viewBox="0 0 420 190" role="img" aria-label={`${title}曲线`}>
      {[0, 0.5, 1].map(v => <g key={v}><line x1="40" x2="405" y1={155 - v * 135} y2={155 - v * 135} stroke="#e7eaed" /><text x="2" y={159 - v * 135}>{(v * max).toFixed(2)}</text></g>)}
      {series.map(([key, label, color]) => <polyline key={key} aria-label={label} fill="none" stroke={color} strokeWidth="2"
        points={points.filter(p => typeof p[key] === "number" && Number.isFinite(p[key])).map(p => `${40 + p.epoch / maxEpoch * 365},${155 - p[key]! / max * 135}`).join(" ")} />)}
      <text x="40" y="180">0</text><text x="350" y="180">Epoch {maxEpoch}</text>
    </svg> : <div className="chart-empty">暂无指标</div>}
    <div className="chart-legend">{series.map(([key, label, color]) => <span key={key}><i style={{ background: color }} />{label}</span>)}</div>
  </figure>;
}
