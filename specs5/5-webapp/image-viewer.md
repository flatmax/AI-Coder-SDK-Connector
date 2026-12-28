# Image Viewer

Read-only viewer for one raster image: PNG, JPEG, GIF or WebP. It is the third
viewer in the shell's background layer, beside the diff viewer and the SVG viewer
([shell.md § Viewer Background](shell.md#viewer-background)). `webapp/src/image-viewer.js`.

Added 2026-12-13 at the user's request: *"if I click on an image file in the picker then it shows up
for viewing … I don't need to be able to edit them just visualise them."* Before this, every non-SVG
path routed to the diff viewer, which refuses binary files with a toast. So clicking an image in the file
tree, on a tool card's file chip or on a chat mention opened nothing
([plan-ag/risks.md § AG-R-39](../plan-ag/risks.md#ag-r-39)).

## Routing

`viewerForPath` (`webapp/src/viewer-routing.js`) sends `.png`, `.jpg`, `.jpeg`, `.gif` and `.webp`, in
any case, to this viewer. The extension list is `isRasterImagePath` in the same module. The tool cards'
thumbnails (`chat-panel/tool-images.js`) and the chat's hover preview (`image-paths.js`) use the same
function, so the formats the app draws are defined in one place.

- **A scroll hint does not reroute an image.** An SVG with a `line` or `searchText` goes to the diff
  viewer so the hint can land on its text. An image has no text, so it keeps its route and the viewer
  ignores the hint
- **The shell finds viewers by name, not by a pair of tags.** `viewerTag(name)` and
  `viewerForTag(tag)` map between viewer names and element tags. The navigate handler, Alt+Arrow
  navigation and the `active-file-changed` handler all use them, so adding this viewer did not add a
  third branch to each
- **An absolute path is opened by its repo-relative name.** That is the shell's one normalisation
  ([shell.md § Viewer Background](shell.md#viewer-background)). A path outside the repository has no such
  name and stays absolute

## Reading

The working-tree file is read with `Repo.get_file_base64`. The SVG viewer, the markdown preview and the
tool-card thumbnails use the same read. It reads inside the repository root and nowhere else. An image
outside the repository, opened from a file chip or an image path in the chat, is read with `Repo.get_outside_image`
instead (2026-12-26), which reads images only and refuses collaboration participants
([chat.md § Image Paths](chat.md#image-paths)).

- **A failed open changes nothing on screen.** A toast says *"Could not open {path}: {reason}"* and
  the previous picture stays, as the diff viewer does. An empty read counts as a failure
- **A slow read never lands over a later one.** Each read takes a generation number, and a read that
  finishes after a newer one has started is dropped
- **With no RPC published** the viewer opens the path and says *"Not connected, so the image cannot be
  read."* in place of the picture. It still reports the file open, so the shell foregrounds it
- **It follows the file on disk.** It listens for `files-modified` itself and re-reads when the event
  names the open file (absolute or relative) or names nothing (a commit or reset, which can replace
  it). The shell's other refresh paths call only the diff and SVG viewers, so this listener is the
  whole mechanism. A refresh that fails says so in place of the picture (*"Could not read {path}:
  …"*), with no toast. A deleted file is the usual cause, and nobody asked for that read
- **A picture the browser cannot decode** (a corrupt file, or an extension that misnames the format)
  is replaced with *"{path} could not be drawn as an image."*

## Display

- **Fitted by default, never enlarged.** The picture shrinks to fit the pane and keeps its aspect ratio.
  A picture smaller than the pane is drawn at its own size
- **It zooms with the mouse as the chat's lightbox does** (2026-12-28). Both use `image-zoom.js`, and the
  gestures and their limits are described once, in [chat.md § Images](chat.md#images): the wheel zooms
  about the cursor, a drag moves the picture, a double-click switches between actual size and fitted
- **The corner button** says `1:1` while the picture is fitted and `Fit` while it is zoomed at all. `1:1`
  does nothing to a picture that is already at actual size when fitted
- **A single click does nothing.** It used to switch to actual size, which then scrolled. A click ends
  every drag, so it cannot also be a gesture
- **Opening a different image goes back to fitted.** Reopening the same one keeps the zoom, and so does a
  file rewritten on disk at the same pixel size, so a regenerated picture can be compared at the same spot
- **A zoomed picture stays on the same part when the pane is resized**, as it is when the chat dialog's
  edge is dragged
- **A checkerboard behind the picture**, so transparent areas look transparent rather than taking the
  page colour. Its squares stay the same size on screen at any zoom
- **A floating label** like the SVG viewer's panes: the repo-relative path, and the natural size
  (`1600 × 1100`) once the browser has decoded it
- **Empty state:** the same AIC⚡DC watermark as the other viewers

Checked in a real browser on 2026-12-13, on a Vite dev server with the RPC faked: a 1600×1100 PNG
fitted to 780×536 in a 900×600 pane, a 200×140 picture stayed at 200×140, and a failed open toasted with
the previous picture still up. The zoom was checked the same way on 2026-12-28, in headless Chrome with
real wheel and mouse input: every gesture above, the resize, and eight times actual size. The full shell,
with a real backend and a click in the file tree, has not been driven yet, and nor has Firefox or touch.

## Viewer Contract

The same methods the shell calls on the other two viewers, so it needs no special cases:
`openFile({path, line, searchText})`, `refreshOpenFiles()`, `closeFile(path)`, `hasOpenFiles`,
`relayout()` (nothing to do: the layout is pure CSS) and `getDirtyFiles()` (always empty).
`active-file-changed` reports the open path, or `null` on close, bubbling and composed like the others.

## Persistence

No viewport is saved while this viewer is showing, so a reload opens the picture fitted and its zoom is
lost. The diff branch of `saveViewportState` would otherwise record the hidden diff
viewer's file under the image's turn. The last-open path is still saved on `navigate-file` like any
other, so a reload reopens the image. See [shell.md § File and Viewport
Persistence](shell.md#file-and-viewport-persistence).

## What It Does Not Do

- **Edit or save.** Read-only by request
- **Compare with HEAD.** It shows the working-tree file only. The diff viewer's side-by-side has no
  counterpart here
- **Hold more than one file.** Opening another image replaces the current one
- **Stream large files.** The whole file is sent base64 over the websocket, which is the same limit the
  thumbnails accept. Neither read has a size cap
- **Open from the context menu's "Load in left/right panel".** That action reads with
  `Repo.get_file_content`, which refuses binary files, and dispatches `load-diff-panel` for every
  non-SVG file. It fails for an image with a toast, as it did before. Tracked in
  [`../next.md`](../next.md)
