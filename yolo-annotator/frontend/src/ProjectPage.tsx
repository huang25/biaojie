import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { Alert, App as AntApp, Button, Input, Pagination, Segmented, Skeleton, Tabs, Tag } from "antd";
import { ArrowDownToLine, ArrowRight, Check, ChevronRight, CloudUpload, Grid2X2, Images, List, RefreshCw, Search, SlidersHorizontal } from "lucide-react";
import { api, errorText, previewUrl } from "./api";
import type { Category, ImagePage, ImageStatus, Job, Project } from "./types";
import { EmptyState, IconButton, StatusTag } from "./ui";
import { Metric, useAuth } from "./App";
import { ExportModal, ImportModal, JobTable } from "./Transfer";
import { ProjectSettings } from "./ProjectSettings";
import { Training } from "./Training";
import { ModelService } from "./ModelService";

const emptyPage: ImagePage = { items: [], total: 0, page: 1, per_page: 24 };
export function ProjectPage() {
  const projectId = Number(useParams().projectId);
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") || "images";
  const navigate = useNavigate();
  const { user } = useAuth();
  const { message } = AntApp.useApp();
  const [project, setProject] = useState<Project | null>(null);
  const [categories, setCategories] = useState<Category[]>([]);
  const [images, setImages] = useState<ImagePage>(emptyPage);
  const [jobs, setJobs] = useState<Job[]>([]);
  const jobsRef = useRef<Job[]>([]);
  const [status, setStatus] = useState("all");
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  const [view, setView] = useState("grid");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [importOpen, setImportOpen] = useState(false);
  const [exportOpen, setExportOpen] = useState(false);
  useEffect(() => { setPage(1); setProject(null); setLoading(true); }, [projectId]);
  const imageScope = `${projectId}:${page}:${status}:${query}`;
  const activeImageScope = useRef(imageScope); activeImageScope.current = imageScope;
  const imageRequest = useRef(0);
  const refreshRequest = useRef(0);
  const loadImages = useCallback(async () => {
    const request = ++imageRequest.current;
    const result = await api<ImagePage>(`/projects/${projectId}/images?${new URLSearchParams({
      page: String(page), per_page: "24", status, q: query,
    })}`);
    if (request === imageRequest.current && imageScope === activeImageScope.current) setImages(result);
  }, [projectId, page, status, query]);
  const refresh = useCallback(async () => {
    const request = ++refreshRequest.current;
    setError("");
    try {
      const [p, c, j] = await Promise.all([
        api<Project>(`/projects/${projectId}`), api<Category[]>(`/projects/${projectId}/classes`),
        api<Job[]>(`/projects/${projectId}/jobs`), loadImages(),
      ]);
      if (request === refreshRequest.current && imageScope === activeImageScope.current) {
        setProject(p); setCategories(c); setJobs(j); jobsRef.current = j;
      }
    } catch (e) {
      if (request === refreshRequest.current && imageScope === activeImageScope.current) setError(errorText(e));
    } finally {
      if (request === refreshRequest.current && imageScope === activeImageScope.current) setLoading(false);
    }
  }, [projectId, loadImages]);
  useEffect(() => { const timer = setTimeout(() => void refresh(), 200); return () => clearTimeout(timer); }, [refresh]);
  useEffect(() => {
    let active = true;
    const timer = setInterval(async () => {
      try {
        const next = await api<Job[]>(`/projects/${projectId}/jobs`);
        if (!active) return;
        const changed = JSON.stringify(next) !== JSON.stringify(jobsRef.current);
        jobsRef.current = next; setJobs(next);
        if (changed) {
          await loadImages();
          const nextProject = await api<Project>(`/projects/${projectId}`);
          if (active) setProject(nextProject);
        }
      } catch { /* The next poll can recover after a brief connection loss. */ }
    }, 3000);
    return () => { active = false; clearInterval(timer); };
  }, [projectId, loadImages]);
  if (loading && !project) return <Skeleton active paragraph={{ rows: 8 }} />;
  if (!project) return <Alert type="error" showIcon title={error || "项目不存在"} action={<Link to="/">返回项目空间</Link>} />;
  const canManage = user.is_admin || project.owner_id === user.id;
  const activeClasses = categories.filter(c => !c.archived);
  return <>
    <div className="breadcrumbs"><Link to="/">项目空间</Link><ChevronRight size={13} /><span>{project.name}</span></div>
    <div className="page-heading project-heading"><div><div className="title-with-tag"><h1>{project.name}</h1><Tag bordered={false}>目标检测</Tag></div>
      <p>{project.description || "项目数据集与标注进度"}</p></div>
      <div className="button-group"><Button icon={<ArrowDownToLine size={16} />} onClick={() => setExportOpen(true)}>导出数据集</Button>
        <Button type="primary" icon={<CloudUpload size={17} />} onClick={() => setImportOpen(true)}>导入图片</Button></div></div>
    {error && <Alert type="error" showIcon title={error} closable onClose={() => setError("")} />}
    <div className="metric-strip compact-metrics">
      <Metric label="全部图片" value={project.total} icon={<Images size={20} />} color="blue" />
      <Metric label="待标注" value={project.pending} icon={<Grid2X2 size={20} />} color="gray" />
      <Metric label="标注中" value={project.draft} icon={<SlidersHorizontal size={20} />} color="orange" />
      <Metric label="已完成" value={project.completed} icon={<Check size={20} />} color="green" />
    </div>
    <Tabs activeKey={tab} onChange={key => setParams(key === "images" ? {} : { tab: key })} items={[
      { key: "images", label: "图片库" }, { key: "jobs", label: <>任务记录{jobs.some(j => ["queued", "running"].includes(j.status)) && <i className="activity-dot" />}</> },
      { key: "training", label: "模型训练" }, { key: "inference", label: "模型服务" }, { key: "settings", label: "项目设置" },
    ]} />
    {tab === "images" && <>
      {activeClasses.length === 0 && project.total > 0 && <Alert type="info" showIcon title="尚未设置标注类别"
        action={canManage ? <Button size="small" onClick={() => setParams({ tab: "settings" })}>设置类别</Button> : undefined} />}
      <div className="image-toolbar">
        <Segmented aria-label="图片状态" value={status} onChange={v => { setStatus(String(v)); setPage(1); }} options={[
          { label: "全部图片", value: "all" }, { label: "待标注", value: "pending" }, { label: "标注中", value: "draft" },
          { label: "已完成", value: "completed" }, { label: "异常", value: "invalid" },
        ]} />
        <div className="button-group"><Input aria-label="搜索图片" prefix={<Search size={15} />} placeholder="搜索图片名称" value={query} allowClear onChange={e => { setQuery(e.target.value); setPage(1); }} className="image-search" />
          <IconButton title="刷新图片列表" onClick={() => void refresh()}><RefreshCw size={16} /></IconButton>
          <div className="view-switch"><IconButton title="网格视图" active={view === "grid"} onClick={() => setView("grid")}><Grid2X2 size={16} /></IconButton>
            <IconButton title="列表视图" active={view === "list"} onClick={() => setView("list")}><List size={17} /></IconButton></div></div>
      </div>
      {!images.items.length ? <EmptyState title={status === "all" && !query ? "还没有图片" : "没有符合条件的图片"}
        description={status === "all" && !query ? "导入本地图片，或连接对象存储中的已有数据。" : "调整筛选条件后重试。"}
        action={status === "all" && !query ? <Button type="primary" icon={<CloudUpload size={16} />} onClick={() => setImportOpen(true)}>导入图片</Button> : undefined} />
        : <div className={view === "grid" ? "image-grid" : "image-list"}>
          {images.items.map((image, index) => <button key={image.id} className="image-item" aria-label={`标注 ${image.filename}`}
            onClick={() => navigate(`/projects/${projectId}/annotate/${image.id}?page=${page}&status=${status}&q=${encodeURIComponent(query)}`)}>
            <div className="image-thumbnail"><img src={previewUrl(image.id, true, image.version)} alt={image.filename} loading="lazy" onError={e => { e.currentTarget.style.visibility = "hidden"; }} />
              <span className="thumbnail-index">{String((page - 1) * 24 + index + 1).padStart(3, "0")}</span>
              <div className="thumbnail-open"><ArrowRight size={19} /></div></div>
            <div className="image-item-info"><div className="image-filename" title={image.filename}>{image.filename}</div>
              <div className="image-meta"><span>{image.width} × {image.height}</span><StatusTag status={image.status as ImageStatus} /></div>
              <div className="image-detail-line"><span>{image.source === "cloud" ? "云端图片" : "本地上传"}</span><span>{image.box_count} 个目标</span></div></div>
          </button>)}</div>}
      <div className="pagination-line"><span>共 {images.total.toLocaleString()} 张图片</span>
        <Pagination current={page} total={images.total} pageSize={24} showSizeChanger={false} onChange={setPage} hideOnSinglePage /></div>
    </>}
    {tab === "jobs" && <JobTable jobs={jobs} onRefresh={refresh} />}
    {tab === "training" && <Training key={`training:${projectId}`} projectId={projectId} canManage={canManage} completed={project.completed} />}
    {tab === "inference" && <ModelService key={projectId} projectId={projectId} canManage={canManage} isAdmin={user.is_admin} />}
    {tab === "settings" && <ProjectSettings project={project} categories={categories} canManage={canManage} onRefresh={refresh} />}
    <ImportModal key={`import:${projectId}`} open={importOpen} projectId={projectId} onClose={() => setImportOpen(false)} onCreated={() => { setImportOpen(false); void refresh(); message.success("已提交导入任务"); }} />
    <ExportModal open={exportOpen} projectId={projectId} completed={project.completed} onClose={() => setExportOpen(false)} onCreated={() => {
      setExportOpen(false); setParams({ tab: "jobs" }); void refresh(); message.success("已创建导出任务");
    }} />
  </>;
}
