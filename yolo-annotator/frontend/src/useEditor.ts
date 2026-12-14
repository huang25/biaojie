import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError, errorText, post } from "./api";
import type { Annotation, Box, ImageStatus, Lease } from "./types";
import { historyPush } from "./geometry";

type SaveState = "saved" | "unsaved" | "saving" | "error";
interface LiveEditor {
  imageId: number; boxes: Box[]; version: number; revision: number; dirty: boolean;
  status: ImageStatus; lease: Lease | null; empty_confirmed: boolean;
}
interface LocalDraft { boxes: Box[]; version: number; updatedAt: string }

export function useEditor(imageId: number, userId: number) {
  const [boxes, setBoxes] = useState<Box[]>([]);
  const [status, setStatus] = useState<ImageStatus>("pending");
  const [loading, setLoading] = useState(true);
  const [lease, setLease] = useState<Lease | null>(null);
  const [readOnly, setReadOnlyState] = useState(true);
  const readOnlyRef = useRef(true);
  const setReadOnly = useCallback((value: boolean) => {
    readOnlyRef.current = value;
    setReadOnlyState(value);
  }, []);
  const [error, setError] = useState("");
  const [draftNotice, setDraftNotice] = useState("");
  const [conflictDraft, setConflictDraft] = useState<LocalDraft | null>(null);
  const [saveState, setSaveState] = useState<SaveState>("saved");
  const [historyState, setHistoryState] = useState({ entries: [[]] as Box[][], index: 0 });
  const history = useRef(historyState);
  const live = useRef<LiveEditor>({ imageId, boxes: [], version: 0, revision: 0, dirty: false, status: "pending", lease: null, empty_confirmed: false });
  const inFlight = useRef<Promise<void> | null>(null);
  const generation = useRef(0);
  const [reload, setReload] = useState(0);
  const key = `biaojie:draft:${userId}:${imageId}`;
  const leaseKey = `biaojie:lease:${userId}:${imageId}`;
  const initialImage = useRef(imageId);
  const rememberLease = useCallback((token: string) => {
    try { sessionStorage.setItem(leaseKey, token); } catch { /* Editing still works when browser storage is disabled. */ }
  }, [leaseKey]);
  const persistDraft = useCallback(() => {
    const current = live.current;
    try {
      localStorage.setItem(key, JSON.stringify({ boxes: current.boxes, version: current.version, updatedAt: new Date().toISOString() }));
    } catch { setDraftNotice("本机草稿存储不可用，请保持此页面打开并及时保存到服务器。"); }
  }, [key]);
  const acquire = useCallback(async () => {
    const current = live.current;
    const epoch = generation.current;
    try {
      const result = await post<Lease>(`/images/${imageId}/lease`, current.lease ? { token: current.lease.token } : {});
      if (epoch !== generation.current || current !== live.current) {
        void api(`/images/${imageId}/lease`, { method: "DELETE", body: JSON.stringify({ token: result.token }) }).catch(() => {});
        return false;
      }
      current.lease = result; rememberLease(result.token); setLease(result); setReadOnly(false); setError("");
      return true;
    } catch (e) {
      if (epoch === generation.current && current === live.current) { setReadOnly(true); setError(errorText(e)); }
      return false;
    }
  }, [imageId, rememberLease]);
  useEffect(() => {
    const epoch = ++generation.current;
    let active = true;
    setLoading(true); setLease(null); setReadOnly(true); setError(""); setConflictDraft(null); setDraftNotice("");
    live.current = { imageId, boxes: [], version: 0, revision: 0, dirty: false, status: "pending", lease: null, empty_confirmed: false };
    const current = live.current;
    (async () => {
      try {
        const result = await api<Annotation>(`/images/${imageId}/annotations`);
        if (!active) return;
        let restored: LocalDraft | null = null;
        try { restored = JSON.parse(localStorage.getItem(key) || "null"); } catch { /* Corrupt browser drafts never replace server data. */ }
        const sameVersion = restored && restored.version === result.version && Array.isArray(restored.boxes);
        current.boxes = sameVersion && restored ? restored.boxes : result.boxes;
        current.version = result.version; current.status = sameVersion ? "draft" : result.status;
        current.empty_confirmed = result.empty_confirmed; current.dirty = !!sameVersion;
        setBoxes(current.boxes); setStatus(current.status); setSaveState(sameVersion ? "unsaved" : "saved");
        history.current = { entries: [current.boxes], index: 0 }; setHistoryState(history.current);
        if (restored && !sameVersion) {
          setConflictDraft(restored); setError("服务器标注已更新，本机仍有旧版本草稿。请先下载保留草稿，再加载服务器版本。");
        } else {
          if (sameVersion) setDraftNotice("已恢复本机未同步的草稿");
          try {
            // Reuse a token only on a reload of this tab; a newly opened tab must acquire its own lease.
            const navigation = performance.getEntriesByType("navigation")[0] as PerformanceNavigationTiming | undefined;
            let previousToken: string | null = null;
            try { if (initialImage.current === imageId && navigation?.type === "reload") previousToken = sessionStorage.getItem(leaseKey); } catch {}
            const resultLease = await post<Lease>(`/images/${imageId}/lease`, previousToken ? { token: previousToken } : {});
            if (!active) { await api(`/images/${imageId}/lease`, { method: "DELETE", body: JSON.stringify({ token: resultLease.token }) }); return; }
            current.lease = resultLease; rememberLease(resultLease.token); setLease(resultLease); setReadOnly(false);
          } catch (e) { if (active) setError(errorText(e)); }
        }
      } catch (e) { if (active) setError(errorText(e)); }
      finally { if (active) setLoading(false); }
    })();
    const renew = setInterval(async () => {
      if (!current.lease || !active) return;
      try {
        const renewed = await post<Lease>(`/images/${imageId}/lease`, { token: current.lease.token });
        if (active) { current.lease = renewed; setLease(renewed); }
      } catch (e) { if (active) { setReadOnly(true); setError(`编辑权续期失败：${errorText(e)}`); } }
    }, 25_000);
    return () => {
      active = false; clearInterval(renew);
      if (generation.current === epoch) generation.current++;
      if (current.lease) {
        try { if (sessionStorage.getItem(leaseKey) === current.lease.token) sessionStorage.removeItem(leaseKey); } catch {}
        void fetch(`/api/images/${imageId}/lease`, {
          method: "DELETE", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ token: current.lease.token }), credentials: "include", keepalive: true,
        }).catch(() => {});
      }
    };
  }, [imageId, key, leaseKey, rememberLease, reload]);

  const save = useCallback(async (nextStatus: ImageStatus = "draft", emptyConfirmed = false, force = true) => {
    while (inFlight.current) await inFlight.current.catch(() => {});
    const current = live.current;
    if (readOnlyRef.current) throw new Error("当前为只读模式，请重新获取编辑权");
    if (current.imageId !== imageId || !current.lease) throw new Error("尚未取得编辑权");
    if (!current.dirty && !force) return;
    const epoch = generation.current;
    const revision = current.revision;
    const snapshot = { boxes: current.boxes, version: current.version, lease_token: current.lease.token,
      status: nextStatus, empty_confirmed: emptyConfirmed };
    setSaveState("saving");
    const promise = (async () => {
      try {
        const result = await api<Annotation>(`/images/${imageId}/annotations`, { method: "PUT", body: JSON.stringify(snapshot) });
        if (epoch !== generation.current) return;
        current.version = result.version;
        current.dirty = current.revision !== revision;
        if (!current.dirty) {
          current.status = result.status; current.empty_confirmed = result.empty_confirmed;
          setStatus(result.status); setSaveState("saved"); setError(""); setDraftNotice("");
          try { localStorage.removeItem(key); } catch { /* Server save has already succeeded. */ }
        } else { persistDraft(); setSaveState("unsaved"); }
      } catch (e) {
        if (epoch === generation.current) {
          persistDraft(); setSaveState("error"); setError(errorText(e));
          if (e instanceof ApiError && (e.status === 409 || e.status === 403 || e.status === 401)) {
            setReadOnly(true);
            if (e.status === 409) {
              const server = await api<Annotation>(`/images/${imageId}/annotations`).catch(() => null);
              if (epoch === generation.current && server && server.version !== current.version)
                setConflictDraft({ boxes: current.boxes, version: current.version, updatedAt: new Date().toISOString() });
            }
          }
        }
        throw e;
      }
    })();
    inFlight.current = promise;
    try { await promise; } finally { if (inFlight.current === promise) inFlight.current = null; }
  }, [imageId, key, persistDraft]);

  const applyBoxes = useCallback((next: Box[]) => {
    if (readOnly) return;
    live.current.boxes = next; live.current.revision++; live.current.dirty = true; live.current.status = "draft";
    setBoxes(next); setStatus("draft"); setSaveState("unsaved"); persistDraft();
  }, [readOnly, persistDraft]);
  const commit = useCallback((next: Box[]) => {
    if (readOnly) return;
    history.current = historyPush(history.current.entries, history.current.index, next);
    setHistoryState(history.current); applyBoxes(next);
  }, [readOnly, applyBoxes]);
  const undo = useCallback((direction: -1 | 1) => {
    const nextIndex = history.current.index + direction;
    if (readOnly || nextIndex < 0 || nextIndex >= history.current.entries.length) return;
    history.current = { ...history.current, index: nextIndex };
    setHistoryState(history.current); applyBoxes(history.current.entries[nextIndex]);
  }, [readOnly, applyBoxes]);
  useEffect(() => {
    if (loading || readOnly || !live.current.dirty || saveState === "error") return;
    const timer = setTimeout(() => void save("draft", false, false).catch(() => {}), 900);
    return () => clearTimeout(timer);
  }, [boxes, loading, readOnly, save, saveState]);
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => { if (live.current.dirty) { e.preventDefault(); e.returnValue = ""; } };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, []);
  return { boxes, status, loading, lease, readOnly, error, draftNotice, conflictDraft, saveState, save, commit, undo,
    canUndo: historyState.index > 0, canRedo: historyState.index < historyState.entries.length - 1,
    dirty: () => live.current.dirty, acquire,
    block: (reason: string) => { setReadOnly(true); setError(reason); },
    discardDraft: () => { localStorage.removeItem(key); setReload(v => v + 1); },
  };
}
