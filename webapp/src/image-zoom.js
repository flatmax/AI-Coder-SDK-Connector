// Mouse zoom for a picture: the chat's lightbox and the image viewer.
//
// Governing specs: specs5/5-webapp/chat.md § Images
//                  specs5/5-webapp/image-viewer.md § Display
//
//   wheel         zoom about the cursor (a trackpad pinch arrives the same way)
//   drag          move the zoomed picture
//   double-click  actual size at that point, or back to fitted
//
// The view is written straight onto the <img> as a transform and kept beside
// it here, not in a Lit property. In the chat a property would re-render the
// whole transcript on every wheel tick and pointer move. It also makes the
// reset free: dropping the element drops its view with it.
//
// Offsets are in fitted pictures, not pixels: x = 0.5 is half the fitted width.
// The fitted size follows the window and the chat dialog's edge, and a view
// kept this way stays on the same part of the picture when they move.
//
// One rule bounds the picture: it always covers the rectangle it filled when
// fitted. So it cannot be dragged off the screen, zooming out converges on the
// fitted position with no jump at the end, and every part of the picture can be
// brought into that rectangle, which sits clear of the buttons.

/** Zoom per wheel pixel. The SVG editor's rate: about 15% a notch. */
const WHEEL_RATE = 0.0015;

/** The same for a trackpad pinch, whose deltas are far smaller. */
const PINCH_RATE = 0.01;

/** Pixels in a wheel "line", for browsers that report lines (Firefox). */
const LINE_PX = 16;

/** How far past the picture's own pixels the zoom goes. */
const MAX_PAST_ACTUAL = 8;

/** The least a double-click zooms, for a picture already at actual size. */
const MIN_STEP_IN = 2;

/** @type {WeakMap<HTMLImageElement, {scale: number, x: number, y: number}>} */
const views = new WeakMap();

/** @type {WeakMap<HTMLImageElement, {id: number, x: number, y: number}>} */
const drags = new WeakMap();

const FITTED = Object.freeze({ scale: 1, x: 0, y: 0 });

const clamp = (n, low, high) => Math.min(Math.max(n, low), high);

const viewOf = (img) => views.get(img) ?? FITTED;

/**
 * Hold `view` to the rule above. The offset is the distance of the picture's
 * centre from where it sits when fitted.
 */
export function boundView(view) {
  const scale = Math.max(view.scale, 1);
  const room = (scale - 1) / 2;
  return {
    scale,
    x: clamp(view.x, -room, room),
    y: clamp(view.y, -room, room),
  };
}

/**
 * Zoom `view` to `scale`, keeping the part of the picture under `point` where
 * it is. `point` is measured from the centre of the fitted picture.
 */
export function zoomView(view, scale, point) {
  const ratio = scale / view.scale;
  return boundView({
    scale,
    x: point.x - (point.x - view.x) * ratio,
    y: point.y - (point.y - view.y) * ratio,
  });
}

/** The zoom factor one wheel event asks for. */
export function wheelFactor(event) {
  const delta = event.deltaMode === 1 ? event.deltaY * LINE_PX : event.deltaY;
  if (!Number.isFinite(delta)) return 1;
  const rate = event.ctrlKey ? PINCH_RATE : WHEEL_RATE;
  return clamp(Math.exp(-delta * rate), 0.1, 10);
}

/**
 * The fitted picture on screen: its size and its centre. Read back from the
 * drawn box and not from `offsetWidth`, which is rounded to a whole pixel, an
 * error that the zoom would multiply.
 */
function fittedBox(img) {
  const { scale, x, y } = viewOf(img);
  const box = img.getBoundingClientRect();
  const width = box.width / scale || 1;
  const height = box.height / scale || 1;
  return {
    width,
    height,
    left: box.left + box.width / 2 - x * width,
    top: box.top + box.height / 2 - y * height,
  };
}

/** The scale that draws one picture pixel per screen pixel; at least 1. */
function actualScale(img) {
  return Math.max(img.naturalWidth / fittedBox(img).width || 1, 1);
}

/** Where the pointer is, measured from the centre of the fitted picture. */
function pointFrom(img, event) {
  const box = fittedBox(img);
  return {
    x: (event.clientX - box.left) / box.width,
    y: (event.clientY - box.top) / box.height,
  };
}

function show(img, view) {
  const zoomed = view.scale > 1;
  views.set(img, view);
  img.classList.toggle('zoomed', zoomed);
  // For a style that should not grow with the picture, like its outline.
  img.style.setProperty('--zoom', view.scale);
  img.style.transform = zoomed
    ? `translate(${view.x * 100}%, ${view.y * 100}%) scale(${view.scale})`
    : '';
}

function zoomTo(img, scale, point) {
  const target = clamp(scale, 1, actualScale(img) * MAX_PAST_ACTUAL);
  show(img, zoomView(viewOf(img), target, point));
}

/** Whether the picture is drawn larger than fitted. */
export function isZoomed(img) {
  return viewOf(img).scale > 1;
}

/** Back to fitted. Also run when the element is given another picture. */
export function resetZoom(img) {
  drags.delete(img);
  img.classList.remove('dragging');
  show(img, FITTED);
}

/** Actual size about the picture's centre. Nothing if it is already there. */
export function zoomToActual(img) {
  zoomTo(img, actualScale(img), { x: 0, y: 0 });
}

/**
 * Wheel anywhere over the element holding the picture. The default is always
 * prevented: Ctrl with the wheel, and a pinch, would otherwise zoom the whole
 * app around it.
 */
export function onZoomWheel(event) {
  event.preventDefault();
  const img = event.currentTarget.querySelector('img');
  if (!img) return;
  zoomTo(img, viewOf(img).scale * wheelFactor(event), pointFrom(img, event));
}

export function onZoomDoubleClick(event) {
  const img = event.currentTarget;
  if (isZoomed(img)) {
    resetZoom(img);
  } else {
    zoomTo(
      img,
      Math.max(actualScale(img), MIN_STEP_IN),
      pointFrom(img, event),
    );
  }
}

export function onZoomPointerDown(event) {
  const img = event.currentTarget;
  if (event.button !== 0 || !isZoomed(img)) return;
  // Where on the picture's offset the pointer took hold.
  const view = viewOf(img);
  const point = pointFrom(img, event);
  drags.set(img, {
    id: event.pointerId,
    x: view.x - point.x,
    y: view.y - point.y,
  });
  // Captured, so the drag survives leaving the picture, and the click that
  // ends it lands on the picture and not on the lightbox's backdrop, which
  // would close it.
  img.setPointerCapture?.(event.pointerId);
  img.classList.add('dragging');
}

export function onZoomPointerMove(event) {
  const img = event.currentTarget;
  const drag = drags.get(img);
  if (!drag || drag.id !== event.pointerId) return;
  const point = pointFrom(img, event);
  show(
    img,
    boundView({
      scale: viewOf(img).scale,
      x: point.x + drag.x,
      y: point.y + drag.y,
    }),
  );
}

export function onZoomPointerEnd(event) {
  const img = event.currentTarget;
  if (drags.get(img)?.id !== event.pointerId) return;
  drags.delete(img);
  img.classList.remove('dragging');
}
