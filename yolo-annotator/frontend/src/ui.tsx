import { Tooltip, Button, Tag } from "antd";
import type { ReactNode } from "react";
import { Focus, ImageOff } from "lucide-react";
import type { ImageStatus } from "./types";

export function Brand({ compact = false }: { compact?: boolean }) {
  return <div className={`brand ${compact ? "compact" : ""}`}>
    <div className="brand-mark"><Focus size={23} strokeWidth={2} /></div>
    {!compact && <div><strong>标界</strong><span>ANNOTATION WORKSPACE</span></div>}
  </div>;
}
export function IconButton({ title, children, active, danger, disabled, onClick }: {
  title: string; children: ReactNode; active?: boolean; danger?: boolean;
  disabled?: boolean; onClick?: () => void;
}) {
  return <Tooltip title={title}><Button type="text" className={`icon-button ${active ? "active" : ""}`}
    aria-label={title} danger={danger} disabled={disabled} onClick={onClick}>{children}</Button></Tooltip>;
}
const statuses: Record<ImageStatus, { label: string; color: string }> = {
  pending: { label: "待标注", color: "default" }, draft: { label: "标注中", color: "gold" },
  completed: { label: "已完成", color: "green" }, invalid: { label: "源图片异常", color: "red" },
};
export function StatusTag({ status }: { status: ImageStatus }) {
  return <Tag bordered={false} color={statuses[status].color}><span className={`status-dot ${status}`} />{statuses[status].label}</Tag>;
}
export function EmptyState({ title, description, action }: { title: string; description?: string; action?: ReactNode }) {
  return <div className="empty-state"><div className="empty-icon"><ImageOff size={30} strokeWidth={1.4} /></div>
    <h3>{title}</h3>{description && <p>{description}</p>}{action}</div>;
}
export const palette = ["#278d71", "#e39732", "#5681dc", "#db6571", "#8c69bd", "#21a1ac", "#d16434", "#718644"];
