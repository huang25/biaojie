export interface User { id: number; username: string; display_name: string; is_admin: boolean }
export interface Project {
  id: number; name: string; description: string; owner_id: number; created_at: string;
  total: number; pending: number; draft: number; completed: number;
  default_storage_id?: number | null;
}
export interface Category { id: number; class_id: number; name: string; color: string; archived: boolean }
export interface Box { id: string; class_id: number; x: number; y: number; width: number; height: number }
export type ImageStatus = "pending" | "draft" | "completed" | "invalid";
export interface DatasetImage {
  id: number; project_id: number; filename: string; width: number; height: number;
  status: ImageStatus; version: number; box_count: number; source: "upload" | "cloud"; created_at: string;
}
export interface ImagePage { items: DatasetImage[]; total: number; page: number; per_page: number }
export interface Annotation { boxes: Box[]; version: number; status: ImageStatus; empty_confirmed: boolean }
export interface Lease { token: string; expires_at: string; username: string }
export interface Member { user_id: number; username: string; display_name: string; role: string }
export interface Job {
  id: number; project_id: number; kind: "upload" | "cloud" | "export";
  status: "queued" | "running" | "completed" | "failed" | "expired";
  total: number; processed: number; succeeded: number; failed: number;
  errors: { filename: string; message: string }[];
  created_at: string; finished_at: string | null; expires_at: string | null;
}
export interface StorageConfig {
  id: number; name: string; endpoint: string; bucket: string; region: string;
  allowed_prefix: string; enabled: boolean; project_ids: number[];
}
export interface ProjectStorages { items: StorageConfig[]; default_storage_id: number | null }
export type TrainingStatus = "queued" | "preparing" | "running" | "exporting" | "completed" | "failed" | "cancelled" | "interrupted" | "export_failed";
export interface TrainingParams { epochs: number; batch: number; imgsz: number; train_ratio: number; seed: number }
export interface TrainingRun {
  id: number; project_id: number; created_by: number; snapshot_id: number; storage_id: number;
  model: string; status: TrainingStatus; params: TrainingParams; epoch: number; device_id: string | null;
  created_at: string; started_at: string | null; finished_at: string | null; error: string | null;
  artifacts: { name: string; size: number; sha256: string }[]; source_run_id: number | null;
}
export interface TrainingMetric {
  epoch: number; train_loss: number | null; val_loss: number | null; precision: number | null;
  recall: number | null; map50: number | null; map5095: number | null;
}
