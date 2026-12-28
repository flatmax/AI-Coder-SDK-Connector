// Tests for webapp/src/chat-panel/lightbox-zoom.js — the lightbox's mouse zoom.
//
// jsdom lays nothing out, so the picture's box is stubbed: 400×300 when
// fitted, centred on (500, 400), from a 1600×1200 file. The stub applies the
// transform the module writes, so each reading follows from the last one.

import { describe, expect, it } from 'vitest';

import { boundView, wheelFactor, zoomView } from './lightbox-zoom.js';
import { mountPanel, settle } from './test-helpers.js';

const FIT = { width: 400, height: 300 };
const CENTRE = { x: 500, y: 400 };
const SRC = 'data:image/png;base64,X';

/** The view the module last wrote, read back off the element. */
function viewOf(img) {
  const found = /^translate\((.+)px, (.+)px\) scale\((.+)\)$/.exec(
    img.style.transform,
  );
  if (!found) return { x: 0, y: 0, scale: 1 };
  return { x: +found[1], y: +found[2], scale: +found[3] };
}

/** Which part of the picture is at a screen point, from its centre, in px. */
function pictureAt(img, x, y) {
  const view = viewOf(img);
  return [
    (x - CENTRE.x - view.x) / view.scale,
    (y - CENTRE.y - view.y) / view.scale,
  ];
}

async function openLightbox() {
  const panel = mountPanel();
  await settle(panel);
  panel._lightboxImage = SRC;
  await settle(panel);
  const img = panel.shadowRoot.querySelector('.lightbox-image');
  Object.defineProperties(img, {
    offsetWidth: { value: FIT.width },
    offsetHeight: { value: FIT.height },
    naturalWidth: { value: 1600 },
    naturalHeight: { value: 1200 },
  });
  img.getBoundingClientRect = () => {
    const { x, y, scale } = viewOf(img);
    const width = FIT.width * scale;
    const height = FIT.height * scale;
    return {
      left: CENTRE.x + x - width / 2,
      top: CENTRE.y + y - height / 2,
      width,
      height,
    };
  };
  return {
    panel,
    img,
    backdrop: panel.shadowRoot.querySelector('.lightbox-backdrop'),
  };
}

function wheel(target, x, y, deltaY, extra = {}) {
  const event = new WheelEvent('wheel', {
    clientX: x,
    clientY: y,
    deltaY,
    bubbles: true,
    cancelable: true,
    ...extra,
  });
  target.dispatchEvent(event);
  return event;
}

function pointer(target, type, x, y, extra = {}) {
  const event = new MouseEvent(type, {
    clientX: x,
    clientY: y,
    button: 0,
    bubbles: true,
    ...extra,
  });
  Object.defineProperty(event, 'pointerId', { value: extra.pointerId ?? 1 });
  target.dispatchEvent(event);
}

const doubleClick = (img, x, y) =>
  img.dispatchEvent(
    new MouseEvent('dblclick', { clientX: x, clientY: y, bubbles: true }),
  );

describe('the view', () => {
  it('keeps the point under the cursor where it is', () => {
    const point = { x: 120, y: -60 };
    const before = { scale: 2, x: 30, y: 10 };
    const after = zoomView(before, 5, point, FIT);
    expect((point.x - after.x) / after.scale).toBeCloseTo(
      (point.x - before.x) / before.scale,
    );
    expect((point.y - after.y) / after.scale).toBeCloseTo(
      (point.y - before.y) / before.scale,
    );
  });

  it('always covers the rectangle the fitted picture filled', () => {
    // At 3× there is one fitted width of picture spare on either side.
    expect(boundView({ scale: 3, x: 9999, y: -9999 }, FIT)).toEqual({
      scale: 3,
      x: 400,
      y: -300,
    });
  });

  it('is centred when fitted, wherever it was dragged to', () => {
    const view = boundView({ scale: 1, x: 80, y: 80 }, FIT);
    expect(view).toEqual({ scale: 1, x: 0, y: 0 });
  });
});

describe('wheelFactor', () => {
  it('zooms in rolling away and out rolling back, by the same step', () => {
    const near = wheelFactor({ deltaY: -100, deltaMode: 0 });
    const far = wheelFactor({ deltaY: 100, deltaMode: 0 });
    expect(near).toBeCloseTo(1.16, 2);
    expect(near * far).toBeCloseTo(1);
  });

  it('reads a wheel that reports lines rather than pixels', () => {
    expect(wheelFactor({ deltaY: -3, deltaMode: 1 })).toBeCloseTo(
      wheelFactor({ deltaY: -48, deltaMode: 0 }),
    );
  });

  it('takes a pinch, whose deltas are small, at a higher rate', () => {
    const pinch = wheelFactor({ deltaY: -5, deltaMode: 0, ctrlKey: true });
    expect(pinch).toBeGreaterThan(wheelFactor({ deltaY: -5, deltaMode: 0 }));
  });
});

describe('the lightbox', () => {
  it('zooms about the cursor on the wheel, and back to fitted', async () => {
    const { img } = await openLightbox();
    const spot = pictureAt(img, 600, 350);
    for (let i = 0; i < 5; i += 1) wheel(img, 600, 350, -100);
    expect(viewOf(img).scale).toBeCloseTo(Math.exp(0.75));
    expect(img.classList.contains('zoomed')).toBe(true);
    const now = pictureAt(img, 600, 350);
    expect(now[0]).toBeCloseTo(spot[0]);
    expect(now[1]).toBeCloseTo(spot[1]);

    for (let i = 0; i < 9; i += 1) wheel(img, 600, 350, 100);
    expect(img.style.transform).toBe('');
    expect(img.classList.contains('zoomed')).toBe(false);
  });

  it('stops at eight times actual size', async () => {
    const { img } = await openLightbox();
    for (let i = 0; i < 100; i += 1) wheel(img, 500, 400, -100);
    // 1600 px drawn at 400 is a quarter size, so 8 × 4.
    expect(viewOf(img).scale).toBe(32);
  });

  it('takes the wheel off the picture too, and never leaves it to the browser', async () => {
    const { img, backdrop } = await openLightbox();
    const event = wheel(backdrop, 10, 10, -100, { ctrlKey: true });
    expect(event.defaultPrevented).toBe(true);
    expect(viewOf(img).scale).toBeGreaterThan(1);
  });

  it('drags a zoomed picture, and stops at its edge', async () => {
    const { img } = await openLightbox();
    doubleClick(img, 500, 400);
    const start = viewOf(img);
    pointer(img, 'pointerdown', 500, 400);
    expect(img.classList.contains('dragging')).toBe(true);
    pointer(img, 'pointermove', 470, 440);
    expect(viewOf(img)).toEqual({
      scale: start.scale,
      x: start.x - 30,
      y: start.y + 40,
    });
    pointer(img, 'pointermove', 5000, 440);
    expect(viewOf(img).x).toBe((FIT.width * (start.scale - 1)) / 2);
    pointer(img, 'pointerup', 5000, 440);
    expect(img.classList.contains('dragging')).toBe(false);
    const dropped = viewOf(img);
    pointer(img, 'pointermove', 100, 100);
    expect(viewOf(img)).toEqual(dropped);
  });

  it('does not drag a fitted picture, or with another button', async () => {
    const { img } = await openLightbox();
    pointer(img, 'pointerdown', 500, 400);
    pointer(img, 'pointermove', 450, 400);
    expect(img.style.transform).toBe('');
    doubleClick(img, 500, 400);
    const before = viewOf(img);
    pointer(img, 'pointerdown', 500, 400, { button: 2 });
    pointer(img, 'pointermove', 450, 400);
    expect(viewOf(img)).toEqual(before);
  });

  it('double-clicks to actual size at that spot, then back to fitted', async () => {
    const { img } = await openLightbox();
    const spot = pictureAt(img, 560, 430);
    doubleClick(img, 560, 430);
    expect(viewOf(img).scale).toBe(4);
    expect(pictureAt(img, 560, 430)[0]).toBeCloseTo(spot[0]);
    doubleClick(img, 560, 430);
    expect(img.style.transform).toBe('');
  });

  it('stays open through a zoom, and opens fitted the next time', async () => {
    const { panel, img } = await openLightbox();
    doubleClick(img, 500, 400);
    img.click();
    await settle(panel);
    expect(panel._lightboxImage).toBe(SRC);
    panel._lightboxImage = null;
    await settle(panel);
    panel._lightboxImage = SRC;
    await settle(panel);
    const again = panel.shadowRoot.querySelector('.lightbox-image');
    expect(again.style.transform).toBe('');
  });

  it('fits a different picture given to the same element', async () => {
    const { panel, img } = await openLightbox();
    doubleClick(img, 500, 400);
    panel._lightboxImage = 'data:image/png;base64,Y';
    await settle(panel);
    img.dispatchEvent(new Event('load'));
    expect(img.style.transform).toBe('');
  });

  it('does not re-render the transcript to zoom', async () => {
    const { panel, img } = await openLightbox();
    let renders = 0;
    const update = panel.performUpdate;
    panel.performUpdate = function counted() {
      renders += 1;
      return update.call(this);
    };
    for (let i = 0; i < 5; i += 1) wheel(img, 600, 350, -100);
    await settle(panel);
    expect(renders).toBe(0);
  });
});
