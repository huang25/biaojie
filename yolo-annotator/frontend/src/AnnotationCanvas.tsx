import { useEffect, useRef, useState } from "react";
import { Group, Image as KonvaImage, Layer, Rect, Stage, Text, Transformer } from "react-konva";
import Konva from "konva";
import { Spin } from "antd";
import { ImageOff } from "lucide-react";
import type { Box, Category, DatasetImage } from "./types";
import { boxFromPoints, clampBox, fitImage, imagePoint, type Bounds, type Point } from "./geometry";
import { previewUrl } from "./api";

export type CanvasMode = "select" | "draw" | "pan";
export interface ViewState { scale: number; x: number; y: number }
export function AnnotationCanvas({ image, boxes, categories, mode, activeClass, selected, readOnly,
  showLabels, onSelect, onCommit, view, onView, fitKey, onError }: {
  image: DatasetImage; boxes: Box[]; categories: Category[]; mode: CanvasMode;
  activeClass: number | undefined; selected: string | null; readOnly: boolean; showLabels: boolean;
  onSelect: (id: string | null) => void; onCommit: (boxes: Box[]) => void;
  view: ViewState; onView: (view: ViewState) => void; fitKey: number; onError: (reason: string) => void;
}) {
  const container = useRef<HTMLDivElement>(null);
  const stage = useRef<Konva.Stage>(null);
  const transformer = useRef<Konva.Transformer>(null);
  const rectangles = useRef(new Map<string, Konva.Rect>());
  const errorHandler = useRef(onError); errorHandler.current = onError;
  const [size, setSize] = useState({ width: 600, height: 500 });
  const [bitmap, setBitmap] = useState<HTMLImageElement | null>(null);
  const [imageError, setImageError] = useState(false);
  const [draft, setDraft] = useState<Bounds | null>(null);
  const start = useRef<Point | null>(null);
  useEffect(() => {
    const observer = new ResizeObserver(entries => {
      const bounds = entries[0].contentRect;
      setSize({ width: Math.max(100, bounds.width), height: Math.max(100, bounds.height) });
    });
    if (container.current) observer.observe(container.current);
    return () => observer.disconnect();
  }, []);
  useEffect(() => {
    onView(fitImage(image.width, image.height, size.width, size.height));
  }, [image.id, size.width, size.height, fitKey]);
  useEffect(() => {
    let alive = true;
    setBitmap(null); setImageError(false);
    const element = new window.Image();
    element.onload = () => { if (alive) setBitmap(element); };
    element.onerror = () => { if (alive) { setImageError(true); errorHandler.current("图片读取失败或云端源文件已变化，请返回图片库检查后重新导入。"); } };
    element.src = previewUrl(image.id, false, image.version);
    return () => { alive = false; };
  }, [image.id, image.version]);
  useEffect(() => {
    const node = selected ? rectangles.current.get(selected) : undefined;
    transformer.current?.nodes(node && mode === "select" && !readOnly ? [node] : []);
  }, [selected, boxes, mode, readOnly]);
  const pointer = () => {
    const position = stage.current?.getPointerPosition();
    return position ? imagePoint(position, view, view.scale) : null;
  };
  const finish = () => {
    if (start.current && draft && draft.width >= 1 && draft.height >= 1 && activeClass !== undefined && !readOnly) {
      const id = Array.from(crypto.getRandomValues(new Uint8Array(16)),
        value => value.toString(16).padStart(2, "0")).join("");
      onCommit([...boxes, { id, class_id: activeClass, ...draft }]); onSelect(id);
    }
    start.current = null; setDraft(null);
  };
  const activeColor = categories.find(c => c.class_id === activeClass)?.color || "#218d72";
  return <div ref={container} className={`annotation-stage mode-${mode}`} data-testid="annotation-stage">
    {!bitmap && !imageError && <div className="canvas-loading"><Spin /></div>}
    {imageError && <div className="canvas-loading image-error"><ImageOff size={36} /><p>图片暂时无法读取</p></div>}
    {bitmap && <Stage ref={stage} width={size.width} height={size.height} x={view.x} y={view.y} scaleX={view.scale} scaleY={view.scale}
      draggable={mode === "pan"} onDragEnd={e => {
        if (e.target === stage.current) onView({ ...view, x: e.target.x(), y: e.target.y() });
      }}
      onWheel={e => {
        e.evt.preventDefault();
        const position = stage.current?.getPointerPosition(); if (!position) return;
        const point = imagePoint(position, view, view.scale);
        const scale = Math.max(0.01, Math.min(8, view.scale * (e.evt.deltaY > 0 ? 1 / 1.1 : 1.1)));
        onView({ scale, x: position.x - point.x * scale, y: position.y - point.y * scale });
      }}
      onMouseDown={e => {
        if (mode === "draw" && !readOnly && activeClass !== undefined && e.evt.button === 0) {
          const point = pointer();
          if (point && point.x >= 0 && point.y >= 0 && point.x <= image.width && point.y <= image.height) {
            start.current = point; setDraft({ ...point, width: 0, height: 0 }); onSelect(null);
          }
        } else if (e.target === stage.current && mode === "select") onSelect(null);
      }}
      onMouseMove={() => {
        const point = pointer();
        if (start.current && point) setDraft(boxFromPoints(start.current, point, image.width, image.height));
      }} onMouseUp={finish} onMouseLeave={finish}>
      <Layer>
        <KonvaImage image={bitmap} width={image.width} height={image.height} listening={false} />
        {boxes.map((box, index) => {
          const category = categories.find(c => c.class_id === box.class_id);
          const color = category?.color || "#888";
          return <Group key={box.id}>
            <Rect ref={node => { if (node) rectangles.current.set(box.id, node); else rectangles.current.delete(box.id); }}
              {...box} stroke={color} strokeWidth={(box.id === selected ? 2.5 : 1.5) / view.scale}
              fill={color + (box.id === selected ? "1f" : "09")} draggable={mode === "select" && !readOnly}
              listening={mode === "select"} onClick={() => onSelect(box.id)} onTap={() => onSelect(box.id)}
              onDragStart={() => onSelect(box.id)}
              onDragEnd={e => {
                const bounded = clampBox({ ...box, x: e.target.x(), y: e.target.y() }, image.width, image.height);
                e.target.position({ x: bounded.x, y: bounded.y });
                onCommit(boxes.map(b => b.id === box.id ? { ...b, ...bounded } : b));
              }} onTransformEnd={e => {
                const node = e.target;
                const bounded = clampBox({ x: node.x(), y: node.y(), width: Math.abs(node.width() * node.scaleX()),
                  height: Math.abs(node.height() * node.scaleY()) }, image.width, image.height);
                node.scale({ x: 1, y: 1 }); node.position(bounded);
                onCommit(boxes.map(b => b.id === box.id ? { ...b, ...bounded } : b));
              }} />
            {showLabels && <Group x={box.x} y={Math.max(0, box.y - 22 / view.scale)} listening={false}>
              <Rect width={Math.max(42, (category?.name.length || 2) * 12 + 35) / view.scale} height={22 / view.scale} fill={color} cornerRadius={2 / view.scale} />
              <Text text={`${index + 1}  ${category?.name || `类别 ${box.class_id}`}`} fill="#fff" fontSize={11 / view.scale}
                fontFamily="PingFang SC, sans-serif" x={6 / view.scale} y={5 / view.scale} />
            </Group>}
          </Group>;
        })}
        {draft && <Rect {...draft} stroke={activeColor} strokeWidth={2 / view.scale} dash={[5 / view.scale, 3 / view.scale]} fill={activeColor + "20"} listening={false} />}
        <Transformer ref={transformer} rotateEnabled={false} flipEnabled={false} keepRatio={false} borderStroke="#157f66" anchorStroke="#157f66" anchorFill="#fff"
          anchorSize={7} borderStrokeWidth={1} anchorCornerRadius={1} ignoreStroke
          boundBoxFunc={(oldBox, newBox) => Math.abs(newBox.width) < view.scale || Math.abs(newBox.height) < view.scale ? oldBox : newBox} />
      </Layer>
    </Stage>}
  </div>;
}
