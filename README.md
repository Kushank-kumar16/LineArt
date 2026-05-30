# LineArt Curve Stitch Studio

A Python/PyQt6 desktop app for creating curve-stitching / string-art illusions from editable straight or Bézier baselines.

## Features

- A starter line appears automatically, so there is always something to edit immediately.
- Drag on the canvas to create additional straight baselines.
- Red start and green end handles enlarge on hover/drag and can be repositioned in real time.
- Blue midpoint handle moves or rotates the selected baseline, with sidebar buttons for mode selection.
- **Cubic Bézier baseline mode** with a yellow draggable bend handle plus purple/orange control handles.
- Bézier subdivision uses arc-length sampling, so stitch points are spaced evenly along the physical curve.
- Transparent line-only PNG and PSD export for use as elements in drawing apps; exports are rendered directly from stitch geometry with editable scale and DPI controls, defaulting to 12× / 1200 DPI.
- SVG export with embedded project metadata plus standalone JSON project export.
- Type an alphabet/word and generate separated text-outline baselines for stitch art, without connecting one character/contour into another.
- Background image upload for tracing/reference without including the image in line-only exports.
- Mouse-wheel zoom plus middle-mouse or Space+drag pan.
- Grid and snap toggles.

## Advanced tools included

1. Constraint handles: Shift locks endpoint drags to 45-degree angles; Alt mirrors Bézier control handles; Ctrl asks connected handles to smooth tangents.
2. Smart handle auto-smoothing for connected curve endpoints.
3. Efficient redraw path that preserves active handles while updating stitches live; the grid is painted as a background instead of thousands of scene items.
4. Node graph mode adds an extra non-sequential stitch connection for network-style designs.
5. Multi-stitch families layer extra offset stitch systems between the same baselines.
6. Editable mapping controls: Forward, Reverse, Spiral offset, Wave, plus a mapping offset slider.
7. Curvature/angle-aware coloring mode for heatmap-like generative color.
8. Procedural radial mirror cloning for mandala/kaleidoscope-style repetition.
9. Editable line relaxation adds sinusoidal string tension/organic displacement.
10. Vector/live metadata export via SVG and JSON.
11. Construction mode shows Bézier control handles, tangents, normals, and subdivision notches.

## Install

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Run

```bash
python lineart_app.py
```

## Usage

1. Start with the preloaded guide segment already visible on the canvas.
2. Adjust the red and green endpoint handles.
3. Drag the yellow bend handle to curve the selected baseline quickly, or click **Convert selected to Bézier** for control-handle editing.
4. Drag purple/orange Bézier handles in Construction Mode to fine-tune the curve.
5. Or type an alphabet/word in **Alphabet / text baseline** and click **Make text baseline** to create separated text-outline baselines. Characters and inner/outer contours are kept from stitching into each other.
6. Set divisions with the slider/spinbox; Bézier divisions are equalized by arc length.
7. Click **Next connected line** to add another segment that starts from the previous green endpoint.
8. Choose mapping, mirror, multi-stitch, coloring, and relaxation options as needed.
9. Set **Export scale multiplier** (up to 32×) and **Export DPI** (up to 2400), then use **Export transparent PSD** or **Export PNG** for high-resolution background-less line elements.
