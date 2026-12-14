import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router-dom";
import { Alert, App as AntApp, Button, InputNumber, Modal, Pagination, Select, Spin, Tag, Tooltip } from "antd";
import { ArrowLeft, Check, ChevronLeft, ChevronRight, CircleCheck, Download, Eye, EyeOff, Hand, LockKeyhole, Maximize,
  MousePointer2, Redo2, RefreshCw, Save, Scan, SquareDashed, Trash2, Undo2, ZoomIn, ZoomOut } from "lucide-react";
import { api, errorText, previewUrl } from "./api";
import { useAuth } from "./App";
import type { Category, DatasetImage, ImagePage, Project } from "./types";
import { Brand, IconButton, StatusTag } from "./ui";
import { useEditor } from "./useEditor";
import { clampBox } from "./geometry";
import { AnnotationCanvas, type CanvasMode, type ViewState } from "./AnnotationCanvas";

export function Workspace() {
  const params = useParams();
  const projectId = Number(params.projectId);
  const imageId = Number(params.imageId);
  const [search] = useSearchParams();
  const navigate = useNavigate();
  const { user } = useAuth();
  const { message, modal } = AntApp.useApp();
  const [project, setProject] = useState<Project | null>(null);
  const [image, setImage] = useState<DatasetImage | null>(null);
  const [images, setImages] = useState<ImagePage>({ items: [], total: 0, page: 1, per_page: 24 });
  const [page, setPage] = useState(Number(search.get("page")) || 1);
  const [categories, setCategories] = useState<Category[]>([]);
  const [loadError, setLoadError] = useState("");
  const [mode, setMode] = useState<CanvasMode>("draw");
  const [activeClass, setActiveClass] = useState<number>();
  const [selected, setSelected] = useState<string | null>(null);
  const [view, setView] = useState<ViewState>({ x: 0, y: 0, scale: 1 });
  const [fitKey, setFitKey] = useState(0);
  const [showLabels, setShowLabels] = useState(true);
  const [completing, setCompleting] = useState(false);
  const [previewFailed, setPreviewFailed] = useState(false);
  const editor = useEditor(imageId, user.id);
  const editorRef = useRef(editor); editorRef.current = editor;
  const queryStatus = search.get("status") || "all";
  const query = search.get("q") || "";
  const imageScope = `${projectId}:${page}:${queryStatus}:${query}`;
  const activeImageScope = useRef(imageScope); activeImageScope.current = imageScope;
  const imageRequest = useRef(0);
  useEffect(() => {
    let active = true; setLoadError("");
    Promise.all([api<Project>(`/projects/${projectId}`), api<Category[]>(`/projects/${projectId}/classes`)]).then(([p, c]) => {
      if (!active) return;
      setProject(p); setCategories(c);
      setActiveClass(previous => c.some(v => v.class_id === previous && !v.archived) ? previous : c.find(v => !v.archived)?.class_id);
    }).catch(e => { if (active) setLoadError(errorText(e)); });
    return () => { active = false; };
  }, [projectId]);
  useEffect(() => {
    let active = true; setImage(null); setSelected(null); setPreviewFailed(false);
    api<DatasetImage>(`/images/${imageId}`).then(result => {
      if (active) {
        if (result.project_id !== projectId) setLoadError("图片不属于当前项目");
        else setImage(result);
      }
    }).catch(e => { if (active) setLoadError(errorText(e)); });
    return () => { active = false; };
  }, [imageId, projectId]);
  const loadImages = useCallback(async () => {
    const request = ++imageRequest.current;
    const result = await api<ImagePage>(`/projects/${projectId}/images?${new URLSearchParams({ page: String(page), per_page: "24", status: queryStatus, q: query })}`);
    if (request === imageRequest.current && imageScope === activeImageScope.current) setImages(result);
  }, [projectId, page, queryStatus, query]);
  useEffect(() => { void loadImages().catch(e => setLoadError(errorText(e))); }, [loadImages]);
  useEffect(() => { if (!editor.loading) void loadImages().catch(() => {}); }, [editor.status, editor.loading]);
  const go = useCallback(async (path: string) => {
    try {
      if (editorRef.current.dirty()) {
        if (editorRef.current.readOnly) throw new Error("尚有未同步草稿");
        await editorRef.current.save("draft", false, false);
      }
      navigate(path);
    } catch {
      modal.confirm({ title: "还有未同步的修改", content: "当前草稿会保留在本机浏览器。确认离开此图片？",
        okText: "保留草稿并离开", cancelText: "继续编辑", onOk: () => navigate(path) });
    }
  }, [navigate, modal]);
  const openImage = (id: number) => void go(`/projects/${projectId}/annotate/${id}?${new URLSearchParams({ page: String(page), status: queryStatus, q: query })}`);
  const currentIndex = images.items.findIndex(i => i.id === imageId);
  const adjacent = useCallback((direction: number) => {
    const next = images.items[currentIndex + direction];
    if (next) openImage(next.id);
  }, [images.items, currentIndex, page]);
  useEffect(() => {
    const keyboard = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement;
      if (["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName) || target.isContentEditable || document.querySelector(".ant-modal-wrap:not([style*='display: none'])")) return;
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") { e.preventDefault(); editorRef.current.undo(e.shiftKey ? 1 : -1); }
      else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") { e.preventDefault(); void editorRef.current.save().catch(err => message.error(errorText(err))); }
      else if (e.key.toLowerCase() === "r") setMode("draw");
      else if (e.key.toLowerCase() === "v") setMode("select");
      else if (e.key.toLowerCase() === "h") setMode("pan");
      else if ((e.key === "Delete" || e.key === "Backspace") && selected) { e.preventDefault(); editorRef.current.commit(editorRef.current.boxes.filter(b => b.id !== selected)); setSelected(null); }
      else if (e.key === "ArrowRight") adjacent(1);
      else if (e.key === "ArrowLeft") adjacent(-1);
    };
    window.addEventListener("keydown", keyboard);
    return () => window.removeEventListener("keydown", keyboard);
  }, [selected, adjacent, message]);
  const selectedBox = editor.boxes.find(b => b.id === selected);
  const activeCategories = categories.filter(c => !c.archived);
  const select = (id: string | null) => {
    setSelected(id);
    const box = editor.boxes.find(b => b.id === id);
    if (box && activeCategories.some(c => c.class_id === box.class_id)) setActiveClass(box.class_id);
  };
  const complete = async (emptyConfirmed = false) => {
    if (!editor.boxes.length && !emptyConfirmed) {
      modal.confirm({ title: "确认这张图片没有目标？", content: "该图片将作为无目标样本导出，并生成空标签文件。",
        okText: "确认无目标并完成", cancelText: "继续标注", onOk: () => complete(true) });
      return;
    }
    setCompleting(true);
    try { await editor.save("completed", emptyConfirmed); message.success("标注已完成"); }
    catch (e) { message.error(errorText(e)); } finally { setCompleting(false); }
  };
  const zoom = (factor: number) => setView(current => {
    const element = document.querySelector(".annotation-stage"); if (!element) return current;
    const x = element.clientWidth / 2; const y = element.clientHeight / 2;
    const scale = Math.max(0.01, Math.min(8, current.scale * factor));
    return { scale, x: x - (x - current.x) * scale / current.scale, y: y - (y - current.y) * scale / current.scale };
  });
  const downloadDraft = () => {
    const url = URL.createObjectURL(new Blob([JSON.stringify(editor.conflictDraft || { boxes: editor.boxes }, null, 2)], { type: "application/json" }));
    const a = document.createElement("a"); a.href = url; a.download = `draft-${imageId}.json`; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  const refreshCloudImage = () => modal.confirm({
    title: "重新导入这张云端图片？", content: "将读取云端最新文件并重置已有标注。本机未同步草稿请先下载保留。",
    okText: "重新导入", cancelText: "取消", okButtonProps: { danger: true },
    onOk: async () => {
      try { await api(`/images/${imageId}/refresh`, { method: "POST" }); window.location.reload(); }
      catch (e) { message.error(errorText(e)); throw e; }
    },
  });
  return <div className="workspace">
    <header className="workspace-header">
      <div className="workspace-identity"><IconButton title="返回图片库" onClick={() => void go(`/projects/${projectId}`)}><ArrowLeft size={19} /></IconButton>
        <Brand compact /><span className="workspace-project">{project?.name || "标注工作台"}</span><ChevronRight size={13} /><span className="workspace-filename" title={image?.filename}>{image?.filename || "加载图片…"}</span></div>
      <div className="workspace-header-actions">
        <span className={`save-indicator ${editor.saveState}`}>{editor.saveState === "saving" ? <Spin size="small" /> : editor.saveState === "error" ? <RefreshCw size={14} /> : <CircleCheck size={14} />}
          {({ saved: "已保存", unsaved: "有未保存修改", saving: "保存中", error: "保存失败" })[editor.saveState]}</span>
        <Button icon={<Save size={15} />} disabled={editor.readOnly || editor.loading} onClick={() => void editor.save().catch(e => message.error(errorText(e)))}>保存草稿</Button>
        <Button type="primary" icon={<Check size={16} />} disabled={editor.readOnly || editor.loading || !image} loading={completing} onClick={() => void complete()}>完成标注</Button>
      </div>
    </header>
    <div className="workspace-body">
      <aside className="filmstrip">
        <div className="panel-heading"><h2>项目图片</h2><span>{images.total}</span></div>
        <div className="filmstrip-filter"><span>{queryStatus === "all" ? "全部图片" : queryStatus === "completed" ? "已完成" : queryStatus === "draft" ? "标注中" : queryStatus === "invalid" ? "异常图片" : "待标注"}</span><span>第 {page} 页</span></div>
        <div className="filmstrip-items">{images.items.map((item, i) => <button key={item.id} className={`filmstrip-item ${item.id === imageId ? "selected" : ""}`}
          onClick={() => openImage(item.id)} title={item.filename}><div className="filmstrip-thumbnail"><img loading="lazy" src={previewUrl(item.id, true, item.version)} alt="" onError={e => { e.currentTarget.style.visibility = "hidden"; }} />
            {item.status === "completed" && <span><Check size={10} /></span>}</div>
          <div><strong>{item.filename}</strong><small><span>{String((page - 1) * 24 + i + 1).padStart(3, "0")}</span><StatusTag status={item.id === imageId ? editor.status : item.status} /></small></div></button>)}</div>
        <div className="filmstrip-pagination"><Pagination simple current={page} total={images.total} pageSize={24} onChange={setPage} showSizeChanger={false} /></div>
      </aside>
      <section className="canvas-column">
        <div className="canvas-toolbar"><div className="tool-mode-group">
          <IconButton title="选择 (V)" active={mode === "select"} onClick={() => setMode("select")}><MousePointer2 size={18} /></IconButton>
          <IconButton title="矩形框 (R)" active={mode === "draw"} disabled={editor.readOnly || !activeCategories.length} onClick={() => setMode("draw")}><SquareDashed size={19} /></IconButton>
          <IconButton title="平移 (H)" active={mode === "pan"} onClick={() => setMode("pan")}><Hand size={18} /></IconButton>
        </div><i className="toolbar-divider" />
          <IconButton title="撤销 (Ctrl+Z)" disabled={!editor.canUndo || editor.readOnly} onClick={() => editor.undo(-1)}><Undo2 size={17} /></IconButton>
          <IconButton title="重做 (Ctrl+Shift+Z)" disabled={!editor.canRedo || editor.readOnly} onClick={() => editor.undo(1)}><Redo2 size={17} /></IconButton>
          <i className="toolbar-divider" /><IconButton title={showLabels ? "隐藏标签" : "显示标签"} active={showLabels} onClick={() => setShowLabels(v => !v)}>{showLabels ? <Eye size={18} /> : <EyeOff size={18} />}</IconButton>
          <div className="toolbar-spacer" /><IconButton title="缩小" onClick={() => zoom(1 / 1.2)}><ZoomOut size={17} /></IconButton><span className="zoom-percent">{Math.round(view.scale * 100)}%</span>
          <IconButton title="放大" onClick={() => zoom(1.2)}><ZoomIn size={17} /></IconButton><IconButton title="适应画布" onClick={() => setFitKey(v => v + 1)}><Scan size={18} /></IconButton>
        </div>
        {(editor.error || loadError) && <div className="canvas-alert"><Alert type={editor.readOnly ? "warning" : "error"} showIcon title={loadError || editor.error}
          action={<div className="button-group">{editor.conflictDraft ? <>
            <Button size="small" icon={<Download size={13} />} onClick={downloadDraft}>下载本机草稿</Button>
            <Button size="small" onClick={() => modal.confirm({ title: "加载服务器标注？", content: "本机旧草稿将被清除，请先下载保留。", okText: "加载服务器版本", cancelText: "取消", onOk: editor.discardDraft })}>加载服务器版本</Button>
          </> : !loadError && <Button size="small" onClick={async () => { if (await editor.acquire()) { if (editor.dirty()) void editor.save().catch(() => {}); } }}>重新获取编辑权</Button>}
            {image?.source === "cloud" && (image.status === "invalid" || previewFailed) && (user.is_admin || project?.owner_id === user.id) &&
              <Button size="small" danger onClick={refreshCloudImage}>重新导入图片</Button>}</div>} /></div>}
        {editor.draftNotice && <div className="canvas-alert"><Alert type="info" showIcon title={editor.draftNotice} /></div>}
        {!activeCategories.length && categories.length === 0 && !editor.loading && <div className="canvas-alert"><Alert type="info" title="请先添加项目标注类别"
          action={<Button size="small" onClick={() => void go(`/projects/${projectId}?tab=settings`)}>项目设置</Button>} /></div>}
        {image && !editor.loading ? <AnnotationCanvas image={image} boxes={editor.boxes} categories={categories} mode={mode} activeClass={activeClass}
          selected={selected} readOnly={editor.readOnly} showLabels={showLabels} onSelect={select} onCommit={editor.commit}
          view={view} onView={setView} fitKey={fitKey} onError={reason => { setPreviewFailed(true); editor.block(reason); }} /> : <div className="canvas-placeholder">{!loadError && <Spin />}</div>}
        <div className="canvas-bottom"><span>{image ? `${image.width} × ${image.height} px` : "—"}<i />{editor.boxes.length} 个目标</span>
          <div className="button-group"><IconButton title="上一张图片" disabled={currentIndex <= 0} onClick={() => adjacent(-1)}><ChevronLeft size={17} /></IconButton>
            <span className="canvas-counter">{currentIndex >= 0 ? (page - 1) * 24 + currentIndex + 1 : "—"} / {images.total}</span>
            <IconButton title="下一张图片" disabled={currentIndex < 0 || currentIndex >= images.items.length - 1} onClick={() => adjacent(1)}><ChevronRight size={17} /></IconButton></div>
          <span className={`lease-indicator ${editor.readOnly ? "locked" : ""}`}><LockKeyhole size={12} />{editor.readOnly ? "只读模式" : "编辑中"}</span></div>
      </section>
      <aside className="objects-panel">
        <div className="panel-heading"><h2>标注对象</h2><span>{editor.boxes.length}</span></div>
        <div className="category-panel"><div className="small-heading">当前类别</div>
          <Select aria-label="当前标注类别" value={activeClass} onChange={setActiveClass} placeholder="选择类别" style={{ width: "100%" }}
            options={activeCategories.map(c => ({ value: c.class_id, label: <div className="category-name"><i style={{ background: c.color }} />{c.name}<span className="category-id">{c.class_id}</span></div> }))} />
          <div className="category-quick">{activeCategories.slice(0, 6).map(c => <button key={c.id} className={activeClass === c.class_id ? "selected" : ""} onClick={() => setActiveClass(c.class_id)}>
            <i style={{ background: c.color }} />{c.name}<span>{editor.boxes.filter(b => b.class_id === c.class_id).length}</span></button>)}</div></div>
        <div className="objects-heading"><span>全部对象</span><IconButton title="删除选中对象" danger disabled={!selected || editor.readOnly} onClick={() => { editor.commit(editor.boxes.filter(b => b.id !== selected)); setSelected(null); }}><Trash2 size={14} /></IconButton></div>
        <div className="objects-list">
          {editor.boxes.length === 0 && <div className="objects-empty"><SquareDashed size={30} strokeWidth={1} /><span>暂无标注对象</span></div>}
          {editor.boxes.map((box, i) => {
            const c = categories.find(c => c.class_id === box.class_id);
            return <button key={box.id} className={`object-row ${selected === box.id ? "selected" : ""}`} onClick={() => { select(box.id); setMode("select"); }}>
              <span className="object-number">{String(i + 1).padStart(2, "0")}</span><i style={{ background: c?.color }} /><strong>{c?.name || `类别 ${box.class_id}`}</strong>
              <span className="object-size">{Math.round(box.width)} × {Math.round(box.height)}</span></button>;
          })}
        </div>
        {selectedBox && image && <div className="object-properties"><div className="small-heading">目标详情</div>
          <Select aria-label="目标类别" value={selectedBox.class_id} disabled={editor.readOnly} style={{ width: "100%" }} onChange={value => editor.commit(editor.boxes.map(b => b.id === selected ? { ...b, class_id: value } : b))}
            options={categories.filter(c => !c.archived || c.class_id === selectedBox.class_id).map(c => ({ value: c.class_id, label: c.name, disabled: c.archived }))} />
          <div className="coordinate-grid">{(["x", "y", "width", "height"] as const).map(field => <label key={field}><span>{({ x: "X", y: "Y", width: "宽", height: "高" })[field]}</span>
            <InputNumber aria-label={`目标${field}`} value={Math.round(selectedBox[field] * 10) / 10} min={field === "width" || field === "height" ? 1 : 0}
              step={1} disabled={editor.readOnly} controls={false} onChange={value => {
                if (value === null) return;
                const bounded = clampBox({ ...selectedBox, [field]: value }, image.width, image.height);
                editor.commit(editor.boxes.map(b => b.id === selected ? { ...b, ...bounded } : b));
              }} /></label>)}</div></div>}
        <div className="workspace-status"><StatusTag status={editor.status} /><span>{editor.status === "completed" ? "已纳入可导出数据" : "完成后可导出"}</span></div>
      </aside>
    </div>
  </div>;
}
