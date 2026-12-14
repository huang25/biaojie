import { useEffect, useRef, useState } from "react";
import { Alert, App as AntApp, Button, Form, Input, InputNumber, Modal, Pagination, Progress, Slider, Spin, Table, Tabs, Tag } from "antd";
import { ArrowDownToLine, Check, Cloud, FileImage, FolderOpen, RefreshCw, Upload, X } from "lucide-react";
import { api, dateText, errorText, post } from "./api";
import type { Job } from "./types";
import { EmptyState, IconButton } from "./ui";
import { StorageSelect } from "./Storage";

export function ImportModal({ open, projectId, onClose, onCreated }: {
  open: boolean; projectId: number; onClose: () => void; onCreated: () => void;
}) {
  const [tab, setTab] = useState("local");
  const [files, setFiles] = useState<File[]>([]);
  const [prefix, setPrefix] = useState("");
  const [busy, setBusy] = useState(false);
  const [submitted, setSubmitted] = useState(0);
  const [error, setError] = useState("");
  const [dragging, setDragging] = useState(false);
  const [storageId, setStorageId] = useState<number>();
  const [storageReady, setStorageReady] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const folderInput = useRef<HTMLInputElement>(null);
  const addFiles = (incoming: File[]) => {
    const valid = incoming.filter(f => /\.(jpe?g|png|webp)$/i.test(f.name));
    if (valid.length !== incoming.length) setError("已忽略非 JPEG、PNG、WebP 文件");
    const over = valid.find(f => f.size > 50 * 1024 * 1024);
    if (over) setError(`${over.name} 超过单图 50 MB 上限，未加入队列`);
    setFiles(current => {
      const result = new Map(current.map(f => [`${f.webkitRelativePath || f.name}:${f.size}:${f.lastModified}`, f]));
      valid.filter(f => f.size <= 50 * 1024 * 1024).forEach(f => result.set(`${f.webkitRelativePath || f.name}:${f.size}:${f.lastModified}`, f));
      return [...result.values()];
    });
  };
  const submit = async () => {
    setBusy(true); setError(""); setSubmitted(0);
    try {
      if (tab === "cloud") await post(`/projects/${projectId}/imports/cloud`, { prefix, storage_id: storageId });
      else {
        // Small batches keep proxy request sizes bounded; failed submissions retain the remaining files.
        for (let i = 0; i < files.length; i += 3) {
          const data = new FormData();
          if (storageId !== undefined) data.append("storage_id", String(storageId));
          files.slice(i, i + 3).forEach(file => data.append("files", file, file.webkitRelativePath || file.name));
          try { await api(`/projects/${projectId}/imports/upload`, { method: "POST", body: data }); }
          catch (e) { setFiles(files.slice(i)); throw e; }
          setSubmitted(Math.min(i + 3, files.length));
        }
      }
      setFiles([]); setPrefix(""); onCreated();
    } catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  };
  return <Modal title="导入图片" open={open} onCancel={() => !busy && onClose()} width={600}
    maskClosable={!busy} closable={!busy} okText={busy && files.length ? `提交中 ${submitted}/${files.length}` : "开始导入"}
    cancelText="取消" confirmLoading={busy} onOk={submit} okButtonProps={{ disabled: !storageReady || (tab === "local" && !files.length) }}
    afterClose={() => { setFiles([]); setError(""); setSubmitted(0); }}>
    <Tabs activeKey={tab} onChange={setTab} items={[{ key: "local", label: "本地上传", disabled: busy }, { key: "cloud", label: "天翼云导入", disabled: busy }]} />
    {open && <StorageSelect key={projectId} projectId={projectId} value={storageId} onChange={setStorageId} disabled={busy} onReady={setStorageReady} />}
    {error && <Alert type="warning" showIcon title={error} style={{ marginBottom: 16 }} />}
    {tab === "local" ? <>
      <input ref={fileInput} type="file" accept=".jpg,.jpeg,.png,.webp" multiple hidden disabled={busy} onChange={e => { addFiles(Array.from(e.target.files || [])); e.target.value = ""; }} />
      <input ref={folderInput} type="file" {...{ webkitdirectory: "", directory: "" }} multiple hidden disabled={busy} onChange={e => { addFiles(Array.from(e.target.files || [])); e.target.value = ""; }} />
      <div className={`upload-dropzone ${dragging ? "dragging" : ""}`} onDragOver={e => { e.preventDefault(); setDragging(true); }}
        onDragLeave={() => setDragging(false)} onDrop={e => { e.preventDefault(); setDragging(false); if (!busy) addFiles(Array.from(e.dataTransfer.files)); }}>
        <div className="upload-symbol"><Upload size={28} strokeWidth={1.5} /></div><h3>将图片拖到这里</h3>
        <p>JPEG、PNG、WebP · 单张不超过 50 MB</p>
        <div className="button-group"><Button icon={<FileImage size={15} />} onClick={() => fileInput.current?.click()} disabled={busy}>选择图片</Button>
          <Button icon={<FolderOpen size={15} />} onClick={() => folderInput.current?.click()} disabled={busy}>选择文件夹</Button></div>
      </div>
      {files.length > 0 && <div className="upload-selection"><div><strong>已选择 {files.length} 张图片</strong><span>{(files.reduce((s, f) => s + f.size, 0) / 1024 / 1024).toFixed(1)} MB</span></div>
        <ul>{files.slice(0, 6).map((f, i) => <li key={`${f.name}-${i}`}><FileImage size={14} /><span>{f.webkitRelativePath || f.name}</span>
          <IconButton title={`移除 ${f.name}`} disabled={busy} onClick={() => setFiles(files.filter((_, n) => n !== i))}><X size={13} /></IconButton></li>)}</ul>
        {files.length > 6 && <small>另有 {files.length - 6} 张图片</small>}</div>}
    </> : <div className="cloud-import">
      <div className="cloud-heading"><Cloud size={25} /><div><strong>导入云端已有图片</strong><span>使用所选对象存储中的图片</span></div></div>
      <Form layout="vertical"><Form.Item label="对象目录前缀"><Input aria-label="对象目录前缀" value={prefix} onChange={e => setPrefix(e.target.value)} placeholder="例如 datasets/production-line/" disabled={busy} /></Form.Item></Form>
      <Alert type="info" showIcon title="云端图片将建立引用，不会重复上传。源文件变化后需重新导入。" />
    </div>}
  </Modal>;
}

export function ExportModal({ open, projectId, completed, onClose, onCreated }: {
  open: boolean; projectId: number; completed: number; onClose: () => void; onCreated: () => void;
}) {
  const [ratio, setRatio] = useState(80);
  const [seed, setSeed] = useState<number>(42);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  return <Modal title="导出 YOLO 数据集" open={open} onCancel={onClose} okText="创建导出任务" cancelText="取消"
    confirmLoading={busy} okButtonProps={{ disabled: completed === 0 }} onOk={async () => {
      setBusy(true); setError("");
      try { await post(`/projects/${projectId}/exports`, { train_ratio: ratio / 100, seed }); onCreated(); }
      catch (e) { setError(errorText(e)); } finally { setBusy(false); }
    }}>
    {error && <Alert type="error" showIcon title={error} />}
    <div className="export-summary"><div className="export-symbol"><ArrowDownToLine size={24} /></div><div><strong>{completed.toLocaleString()} 张已完成图片</strong><span>图片、YOLO 标签与 data.yaml</span></div><Tag color="green" bordered={false}>ZIP</Tag></div>
    {completed === 0 && <Alert type="warning" showIcon title="请先完成至少一张图片的标注" />}
    <div className="split-label"><strong>数据集划分</strong><span>训练集 {ratio}% <i /> 验证集 {100 - ratio}%</span></div>
    <Slider value={ratio} onChange={setRatio} min={10} max={90} tooltip={{ formatter: v => `${v}%` }} />
    <div className="split-legend"><span><i className="train-dot" />训练集</span><span><i className="val-dot" />验证集</span></div>
    <Form layout="vertical" style={{ marginTop: 24 }}><Form.Item label="随机种子"><InputNumber value={seed} onChange={v => setSeed(v ?? 42)} min={0} max={2147483647} precision={0} style={{ width: "100%" }} /></Form.Item></Form>
    <div className="export-note"><Check size={15} /> 包含已确认无目标的空标签样本<span>下载有效期 24 小时</span></div>
  </Modal>;
}

const jobStatus = { queued: { text: "排队中", color: "default" }, running: { text: "处理中", color: "blue" },
  completed: { text: "已完成", color: "green" }, failed: { text: "失败", color: "red" }, expired: { text: "已过期", color: "default" } };
export function JobTable({ jobs, onRefresh }: { jobs: Job[]; onRefresh: () => void }) {
  const { message } = AntApp.useApp();
  const [detail, setDetail] = useState<Job | null>(null);
  const [errorPage, setErrorPage] = useState(1);
  const [errorDetails, setErrorDetails] = useState<Job["errors"]>([]);
  const [errorTotal, setErrorTotal] = useState(0);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState("");
  const [retrying, setRetrying] = useState<number | null>(null);
  useEffect(() => {
    if (!detail) return;
    let active = true;
    setDetailError(""); setErrorDetails([]);
    if (detail.kind === "export") {
      setErrorDetails(detail.errors); setErrorTotal(detail.errors.length); setDetailLoading(false);
      return;
    }
    setDetailLoading(true);
    api<{ items: Job["errors"]; total: number }>(`/jobs/${detail.id}/errors?page=${errorPage}&per_page=50`)
      .then(result => { if (active) { setErrorDetails(result.total ? result.items : detail.errors); setErrorTotal(result.total || detail.errors.length); } })
      .catch(e => { if (active) setDetailError(errorText(e)); })
      .finally(() => { if (active) setDetailLoading(false); });
    return () => { active = false; };
  }, [detail, errorPage]);
  return <>
    <div className="section-toolbar"><h2>导入与导出记录 <span>{jobs.length}</span></h2><Button icon={<RefreshCw size={14} />} onClick={onRefresh}>刷新</Button></div>
    <div className="table-surface"><Table<Job> rowKey="id" dataSource={jobs} pagination={false} size="middle"
      locale={{ emptyText: <EmptyState title="暂无任务记录" description="导入图片或导出数据集后，任务会显示在这里。" /> }}
      columns={[
        { title: "任务", width: 175, render: (_, j) => <div className="job-title"><span className={`job-icon ${j.kind === "export" ? "export" : ""}`}>{j.kind === "export" ? <ArrowDownToLine size={17} /> : <Upload size={17} />}</span>
          <div><strong>{j.kind === "export" ? "数据集导出" : j.kind === "cloud" ? "云端图片导入" : "本地图片导入"}</strong><span>#{String(j.id).padStart(4, "0")}</span></div></div> },
        { title: "状态", width: 100, render: (_, j) => <Tag bordered={false} color={jobStatus[j.status].color}>{jobStatus[j.status].text}</Tag> },
        { title: "进度", width: 170, render: (_, j) => <div className="job-progress"><span>{j.processed} / {j.total}</span><Progress size="small" showInfo={false} status={j.status === "failed" ? "exception" : undefined} percent={j.total ? Math.round(j.processed / j.total * 100) : 0} /></div> },
        { title: "结果", render: (_, j) => <div className="job-result"><span>{j.succeeded} 成功</span>{j.failed > 0 && <Button type="link" danger size="small" onClick={() => { setErrorPage(1); setDetail(j); }}>{j.failed} 失败</Button>}</div> },
        { title: "创建时间", width: 140, render: (_, j) => <span className="muted">{dateText(j.created_at)}</span> },
        { title: "操作", width: 150, render: (_, j) => <div className="button-group">
          {j.kind === "export" && j.status === "completed" && <Button size="small" icon={<ArrowDownToLine size={14} />} onClick={() => {
            window.location.assign(`/api/jobs/${j.id}/download`);
          }}>下载数据集</Button>}
          {(j.status === "failed" || (j.failed > 0 && j.status === "completed")) && <Button size="small" loading={retrying === j.id} icon={<RefreshCw size={13} />} onClick={async () => {
            setRetrying(j.id);
            try { await post(`/jobs/${j.id}/retry`); onRefresh(); } catch (e) { message.error(errorText(e)); } finally { setRetrying(null); }
          }}>重试</Button>}
        </div> },
      ]} /></div>
    <Modal title="失败明细" open={!!detail} onCancel={() => setDetail(null)} footer={<Button onClick={() => setDetail(null)}>关闭</Button>} width={640}>
      {detailError && <Alert type="error" showIcon title={detailError} action={<Button size="small" onClick={() => setDetail(detail && { ...detail })}>重试</Button>} />}
      <Spin spinning={detailLoading}><div style={{ minHeight: 70, maxHeight: "55vh", overflowY: "auto" }}>
        {errorDetails.map((e, i) => <div className="error-detail" key={i}><strong>{e.filename}</strong><p>{e.message}</p></div>)}
      </div></Spin>
      <Pagination current={errorPage} pageSize={50} total={errorTotal} onChange={setErrorPage} showSizeChanger={false} hideOnSinglePage style={{ marginTop: 16 }} />
    </Modal>
  </>;
}
