// Mouse zoom for the chat's lightbox.
//
// Governing spec: specs5/5-webapp/chat.md § Images
//
//   wheel         zoom about the cursor (a trackpad pinch arrives the same way)
//   drag          move the zoomed picture
//   double-click  actual size at that point, or back to fitted
//
// The view is written straight onto the <img> as a transform and kept beside
// it here, not in a Lit property. A property would re-render the whole
// transcript on every wheel tick and pointer move. It also makes the reset
// free: closing the lightbox drops the element, and its view goes with it.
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

/** @type {WeakMap<HTMLImageElement, {id: number, dx: number, dy: number}>} */
const drags = new WeakMap();

const FITTED = Object.freeze({ scale: 1, x: 0, y: 0 });

const clamp = (n, low, high) => Math.min(Math.max(n, low), high);

/**
 * Hold `view` to the rule above. `size` is the fitted size; the offset is the
 * distance of the picture's centre from where it sits when fitted.
 */
export function boundView(view, size) {
  const scale = Math.max(view.scale, 1);
  const roomX = (size.width * (scale - 1)) / 2;
  const roomY = (size.height * (scale - 1)) / 2;
  return {
    scale,
    x: clamp(view.x, -roomX, roomX),
    y: clamp(view.y, -roomY, roomY),
  };
}

/**
 * Zoom `view` to `scale`, keeping the part of the picture under `point` where
 * it is. `point` is measured from the centre of the fitted picture.
 */
export function zoomView(view, scale, point, size) {
  const ratio = scale / view.scale;
  return boundView(
    {
      scale,
      x: point.x - (point.x - view.x) * ratio,
      y: point.y - (point.y - view.y) * ratio,
    },
    size,
  );
}

/** The zoom factor one wheel event asks for. */
export function wheelFactor(event) {
  const delta = event.deltaMode === 1 ? event.deltaY * LINE_PX : event.deltaY;
  if (!Number.isFinite(delta)) return 1;
  const rate = event.ctrlKey ? PINCH_RATE : WHEEL_RATE;
  return clamp(Math.exp(-delta * rate), 0.1, 10);
}

/** Layout size, which a transform does not change. */
function fittedSize(img) {
  return { width: img.offsetWidth, height: img.offsetHeight };
}

/** The scale that draws one picture pixel per screen pixel; at least 1. */
function actualScale(img) {
  return Math.max(img.naturalWidth / img.offsetWidth || 1, 1);
}

/** Where the pointer is, measured from the centre of the fitted picture. */
function pointFrom(img, event, view) {
  const box = img.getBoundingClientRect();
  return {
    x: event.clientX - (box.left + box.width / 2 - view.x),
    y: event.clientY - (box.top + box.height / 2 - view.y),
  };
}

function show(img, view) {
  const zoomed = view.scale > 1;
  views.set(img, view);
  img.classList.toggle('zoomed', zoomed);
  img.style.transform = zoomed
    ? `translate(${view.x}px, ${view.y}px) scale(${view.scale})`
    : '';
}

function zoomTo(img, scale, event) {
  const view = views.get(img) ?? FITTED;
  const target = clamp(scale, 1, actualScale(img) * MAX_PAST_ACTUAL);
  show(img, zoomView(view, target, pointFrom(img, event, view), fittedSize(img)));
}

/** Back to fitted. Also run when the element is given another picture. */
export function resetLightboxZoom(img) {
  drags.delete(img);
  img.classList.remove('dragging');
  show(img, FITTED);
}

/**
 * Wheel anywhere over the lightbox. The default is always prevented: Ctrl with
 * the wheel, and a pinch, would otherwise zoom the whole app behind it.
 */
export function onLightboxWheel(event) {
  event.preventDefault();
  const img = event.currentTarget.querySelector('.lightbox-image');
  if (!img) return;
  const { scale } = views.get(img) ?? FITTED;
  zoomTo(img, scale * wheelFactor(event), event);
}

export function onLightboxDoubleClick(event) {
  const img = event.currentTarget;
  if ((views.get(img) ?? FITTED).scale > 1) {
    resetLightboxZoom(img);
  } else {
    zoomTo(img, Math.max(actualScale(img), MIN_STEP_IN), event);
  }
}

export function onLightboxPointerDown(event) {
  const img = event.currentTarget;
  const view = views.get(img) ?? FITTED;
  if (event.button !== 0 || view.scale <= 1) return;
  drags.set(img, {
    id: event.pointerId,
    dx: view.x - event.clientX,
    dy: view.y - event.clientY,
  });
  // Captured, so the drag survives leaving the picture, and the click that
  // ends it lands on the picture and not on the backdrop, which would close.
  img.setPointerCapture?.(event.pointerId);
  img.classList.add('dragging');
}

export function onLightboxPointerMove(event) {
  const img = event.currentTarget;
  const drag = drags.get(img);
  if (!drag || drag.id !== event.pointerId) return;
  const { scale } = views.get(img) ?? FITTED;
  show(
    img,
    boundView(
      { scale, x: event.clientX + drag.dx, y: event.clientY + drag.dy },
      fittedSize(img),
    ),
  );
}

export function onLightboxPointerEnd(event) {
  const img = event.currentTarget;
  if (drags.get(img)?.id !== event.pointerId) return;
  drags.delete(img);
  img.classList.remove('dragging');
}
