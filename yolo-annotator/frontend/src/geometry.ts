export interface Point { x: number; y: number }
export interface Bounds extends Point { width: number; height: number }

export function imagePoint(point: Point, offset: Point, scale: number): Point {
  return { x: (point.x - offset.x) / scale, y: (point.y - offset.y) / scale };
}
export function boxFromPoints(a: Point, b: Point, imageWidth: number, imageHeight: number): Bounds {
  const x = Math.max(0, Math.min(imageWidth, Math.min(a.x, b.x)));
  const y = Math.max(0, Math.min(imageHeight, Math.min(a.y, b.y)));
  return { x, y, width: Math.max(0, Math.min(imageWidth, Math.max(a.x, b.x)) - x),
    height: Math.max(0, Math.min(imageHeight, Math.max(a.y, b.y)) - y) };
}
export function clampBox(box: Bounds, imageWidth: number, imageHeight: number): Bounds {
  const width = Math.max(1, Math.min(imageWidth, box.width));
  const height = Math.max(1, Math.min(imageHeight, box.height));
  return { x: Math.max(0, Math.min(imageWidth - width, box.x)),
    y: Math.max(0, Math.min(imageHeight - height, box.y)), width, height };
}
export function fitImage(width: number, height: number, viewportWidth: number, viewportHeight: number) {
  const scale = Math.max(0.001, Math.min((viewportWidth - 40) / width, (viewportHeight - 40) / height, 2));
  return { scale, x: (viewportWidth - width * scale) / 2, y: (viewportHeight - height * scale) / 2 };
}
export function historyPush<T>(entries: T[], index: number, next: T, max = 100) {
  const result = [...entries.slice(0, index + 1), next].slice(-max);
  return { entries: result, index: result.length - 1 };
}
