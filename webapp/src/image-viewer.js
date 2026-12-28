// ImageViewer — shows one raster image, read-only.
//
// Governing spec: specs5/5-webapp/image-viewer.md
//
// The third viewer in the shell's background layer, beside the diff viewer
// and the SVG viewer. `viewerForPath` routes PNG, JPEG, GIF and WebP here;
// before this they went to the diff viewer, which refuses binary files, so
// clicking one in the file tree or on a chip opened nothing.
//
// What it does:
//   - Reads the working-tree file with `Repo.get_file_base64`, the same read
//     the SVG viewer, the markdown preview and the chat's image thumbnails
//     use. A file outside the repository, opened from a chip in the chat,
//     is read with `Repo.get_outside_image` (`imageReadMethod`).
//   - Draws it shrunk to fit the pane, never enlarged, and zooms from there
//     with the mouse as the chat's lightbox does (image-zoom.js). The corner
//     button switches between fitted and actual size.
//   - Reloads when `files-modified` names the open file, so a regenerated
//     picture replaces the old one.
//
// What it does not do: edit, save, compare with HEAD, or keep more than one
// file. A failed open leaves the previous picture up and says why in a toast,
// as the diff viewer does: the open failed, and blanking what was there
// would be a second thing to explain.

import { LitElement, css, html } from 'lit';

import {
  extractBase64Uri,
  getRpcCall,
  rpcErrorMessage,
  unwrapRpc,
} from './diff-viewer/fetch.js';
import {
  isZoomed,
  onZoomDoubleClick,
  onZoomPointerDown,
  onZoomPointerEnd,
  onZoomPointerMove,
  onZoomWheel,
  resetZoom,
  zoomToActual,
} from './image-zoom.js';
import { imageReadMethod, toRepoPath } from './repo-path.js';

export class ImageViewer extends LitElement {
  static properties = {
    /** Path of the open image, or null: repo-relative when it is inside. */
    _path: { type: String, state: true },
    /** Its data URI; '' while nothing could be read. */
    _src: { type: String, state: true },
    /** Why the open image cannot be shown, drawn in its place. */
    _error: { type: String, state: true },
    /** Natural size once the browser has decoded it. */
    _size: { type: Object, state: true },
    /** Drawn larger than fitted. The view itself is image-zoom.js's. */
    _zoomed: { type: Boolean, state: true },
  };

  static styles = css`
    :host {
      display: flex;
      flex-direction: column;
      width: 100%;
      height: 100%;
      overflow: hidden;
      background: var(--bg-primary, #0d1117);
      position: relative;
    }

    .empty-state {
      flex: 1;
      display: flex;
      align-items: center;
      justify-content: center;
      user-select: none;
    }
    .watermark {
      font-size: 8rem;
      opacity: 0.18;
      letter-spacing: -0.05em;
    }
    .watermark .bolt {
      color: var(--accent-primary, #58a6ff);
    }

    /* The pane. The picture is fitted and centred in it, and a zoomed one
     * is cut off at its edge. */
    .frame {
      flex: 1;
      min-height: 0;
      overflow: hidden;
      display: flex;
      padding: 40px 24px 24px;
      box-sizing: border-box;
    }
    .frame img {
      margin: auto;
      display: block;
      max-width: 100%;
      max-height: 100%;
      object-fit: contain;
      cursor: zoom-in;
      user-select: none;
      /* A checkerboard under the picture, so transparency reads as
       * transparency rather than as the page colour. It and the outline
       * are divided by the zoom, to stay the same size on screen. */
      background-color: #e6e6e6;
      background-image:
        conic-gradient(#c4c4c4 25%, transparent 0 50%, #c4c4c4 0 75%, transparent 0);
      background-size: calc(16px / var(--zoom, 1)) calc(16px / var(--zoom, 1));
      box-shadow: 0 0 0 calc(1px / var(--zoom, 1)) rgba(240, 246, 252, 0.15);
      image-rendering: auto;
    }
    .frame img.zoomed {
      cursor: grab;
    }
    .frame img.dragging {
      cursor: grabbing;
    }

    .problem {
      margin: auto;
      max-width: 36rem;
      padding: 16px;
      color: var(--text-secondary, #8b949e);
      text-align: center;
      line-height: 1.5;
    }

    /* Same floating label as the SVG viewer's panes. */
    .label {
      position: absolute;
      top: 8px;
      left: 12px;
      max-width: calc(100% - 80px);
      padding: 2px 8px;
      font-size: 0.7rem;
      font-family: 'SFMono-Regular', Consolas, monospace;
      letter-spacing: 0.03em;
      background: rgba(22, 27, 34, 0.78);
      color: var(--text-secondary, #8b949e);
      border: 1px solid rgba(240, 246, 252, 0.15);
      border-radius: 3px;
      backdrop-filter: blur(4px);
      z-index: 5;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .label .size {
      color: var(--text-primary, #c9d1d9);
      margin-left: 8px;
    }

    .float-btn {
      position: absolute;
      bottom: 12px;
      right: 16px;
      z-index: 10;
      min-width: 28px;
      height: 28px;
      padding: 0 8px;
      background: rgba(22, 27, 34, 0.85);
      color: var(--text-secondary, #8b949e);
      border: 1px solid rgba(240, 246, 252, 0.2);
      border-radius: 4px;
      cursor: pointer;
      font-size: 0.75rem;
      line-height: 1;
      backdrop-filter: blur(4px);
      transition: background 120ms ease, border-color 120ms ease;
    }
    .float-btn:hover {
      background: rgba(240, 246, 252, 0.1);
      border-color: rgba(240, 246, 252, 0.4);
      color: var(--text-primary, #c9d1d9);
    }
  `;

  constructor() {
    super();
    this._path = null;
    this._src = '';
    this._error = '';
    this._size = null;
    this._zoomed = false;
    // Bumped by every read, so a slow read cannot land over a later one.
    this._generation = 0;
    this._onFilesModified = this._onFilesModified.bind(this);
  }

  connectedCallback() {
    super.connectedCallback();
    window.addEventListener('files-modified', this._onFilesModified);
  }

  disconnectedCallback() {
    window.removeEventListener('files-modified', this._onFilesModified);
    super.disconnectedCallback();
  }

  get hasOpenFiles() {
    return this._path !== null;
  }

  /**
   * Open `path`. Resolves once the read has landed or failed.
   *
   * `line` and `searchText` are accepted and ignored: a picture has no
   * lines. The shell sends them to every viewer alike.
   */
  async openFile(opts) {
    const path = opts?.path;
    if (typeof path !== 'string' || !path) return;
    const generation = ++this._generation;
    const read = this._reader(path);
    let src = '';
    if (read) {
      let problem;
      ({ src, problem } = await this._readImage(read, path));
      if (generation !== this._generation) return;
      if (problem) {
        this._toast(`Could not open ${toRepoPath(path)}: ${problem}`);
        return;
      }
    }
    if (path !== this._path) {
      this._size = null;
      this._fit();
    }
    this._path = path;
    this._src = src;
    this._error = read ? '' : 'Not connected, so the image cannot be read.';
    this._dispatchActiveFileChanged();
  }

  /** Re-read the open image from disk. */
  async refreshOpenFiles() {
    const path = this._path;
    const read = this._reader(path);
    if (!path || !read) return;
    const generation = ++this._generation;
    const { src, problem } = await this._readImage(read, path);
    if (generation !== this._generation || path !== this._path) return;
    // Still the open file, so a failure is said in its place. A deleted file
    // is the usual cause, and a toast for a refresh nobody asked for would be
    // noise.
    this._src = problem ? '' : src;
    this._error = problem ? `Could not read ${toRepoPath(path)}: ${problem}` : '';
  }

  closeFile(path) {
    if (path && path !== this._path) return;
    this._generation += 1;
    this._path = null;
    this._src = '';
    this._error = '';
    this._size = null;
    this._zoomed = false;
    this._dispatchActiveFileChanged();
  }

  /** Nothing to measure: the pane is laid out by CSS. */
  relayout() {}

  getDirtyFiles() {
    return [];
  }

  /** The RPC that reads `path`, or null while none is published. */
  _reader(path) {
    const read = getRpcCall()?.[imageReadMethod(path)];
    return typeof read === 'function' ? read : null;
  }

  /** Read `path`: its data URI, or '' and the problem. Never throws. */
  async _readImage(read, path) {
    try {
      const reply = unwrapRpc(await read(path));
      if (reply?.error) {
        return { src: '', problem: String(reply.reason || reply.error) };
      }
      const src = extractBase64Uri(reply);
      return { src, problem: src ? '' : 'the read returned no data' };
    } catch (err) {
      return { src: '', problem: rpcErrorMessage(err) };
    }
  }

  _onFilesModified(event) {
    if (!this._path) return;
    const paths = event?.detail?.paths;
    // An empty list means "something changed, unspecified" (a commit, a
    // reset), which can replace the file, so reload then too.
    if (Array.isArray(paths) && paths.length > 0) {
      const open = toRepoPath(this._path);
      if (!paths.some((p) => toRepoPath(p) === open)) return;
    }
    this.refreshOpenFiles().catch((err) => {
      console.warn('[image-viewer] refresh failed', err);
    });
  }

  _onLoad(event) {
    const img = event.target;
    const { naturalWidth: width, naturalHeight: height } = img;
    // A file rewritten on disk keeps its zoom, so a regenerated picture can be
    // compared at the same spot. One of another size has no same spot.
    if (this._size?.width !== width || this._size?.height !== height) {
      resetZoom(img);
    }
    this._size = { width, height };
    this._zoomed = isZoomed(img);
  }

  _onImageError() {
    // The read worked and the bytes are not a picture the browser can draw:
    // a corrupt file, or a format the extension misnames.
    this._error = `${toRepoPath(this._path)} could not be drawn as an image.`;
  }

  get _img() {
    return this.shadowRoot?.querySelector('.frame img') ?? null;
  }

  _fit() {
    if (this._img) resetZoom(this._img);
    this._zoomed = false;
  }

  _onWheel(event) {
    onZoomWheel(event);
    this._zoomed = this._img !== null && isZoomed(this._img);
  }

  _onDoubleClick(event) {
    onZoomDoubleClick(event);
    this._zoomed = isZoomed(event.currentTarget);
  }

  _onButton() {
    if (this._zoomed) {
      this._fit();
      return;
    }
    zoomToActual(this._img);
    this._zoomed = isZoomed(this._img);
  }

  _toast(message) {
    window.dispatchEvent(
      new CustomEvent('aic-toast', {
        detail: { message, type: 'error' },
        bubbles: false,
      }),
    );
  }

  _dispatchActiveFileChanged() {
    this.dispatchEvent(
      new CustomEvent('active-file-changed', {
        detail: { path: this._path },
        bubbles: true,
        composed: true,
      }),
    );
  }

  render() {
    if (this._path === null) {
      return html`
        <div class="empty-state">
          <div class="watermark">
            <span>AIC</span><span class="bolt">⚡</span><span>DC</span>
          </div>
        </div>
      `;
    }
    const name = toRepoPath(this._path);
    const size = this._size ? `${this._size.width} × ${this._size.height}` : '';
    const showing = this._src && !this._error;
    return html`
      <div class="label" title=${name}>
        ${name}${size ? html`<span class="size">${size}</span>` : null}
      </div>
      <div class="frame" @wheel=${this._onWheel}>
        ${showing
          ? html`<img
              src=${this._src}
              alt=${name}
              draggable="false"
              @load=${this._onLoad}
              @error=${this._onImageError}
              @dblclick=${this._onDoubleClick}
              @pointerdown=${onZoomPointerDown}
              @pointermove=${onZoomPointerMove}
              @pointerup=${onZoomPointerEnd}
              @pointercancel=${onZoomPointerEnd}
            />`
          : html`<div class="problem">${this._error}</div>`}
      </div>
      ${showing
        ? html`<button
            class="float-btn"
            title=${this._zoomed ? 'Fit the pane' : 'Actual size'}
            aria-label=${this._zoomed ? 'Fit the pane' : 'Actual size'}
            @click=${this._onButton}
          >${this._zoomed ? 'Fit' : '1:1'}</button>`
        : null}
    `;
  }
}

customElements.define('aic-image-viewer', ImageViewer);
