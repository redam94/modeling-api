# Provenance of the report template backgrounds

This file records the source of the background images of the built-in report templates in this folder: `light/` and `midnight/`.

The images were generated for this project with the owner's fal account. They are distributed under the licence of this package.

## Generated files

- Model endpoint: `google/nano-banana-2.1` on fal.
- Inputs for all files: `aspect_ratio` `16:9`, `resolution` `2K`, `output_format` `png`, `num_images` `1`. The model output is 2752x1536 pixels.
- Date of all generations: 2026-11-21.
- Each file comes from one generation. No file was generated again.
- The fal request ids are kept by the owner. They are not published in this file.

| File | Model endpoint | Prompt | Date |
| --- | --- | --- | --- |
| `midnight/cover.jpg` | `google/nano-banana-2.1` | Abstract minimalist presentation cover background, 16:9. Pure black #000000 ground: the black background fills the entire image to every edge, no white border, no frame, no margin of another colour. Hairline luminous line-work with a very soft glow. The left 60 percent of the image is completely empty pure black with nothing in it. Only in the right 40 percent: a posterior fan chart drawn as many thin warm orange (#ff9a52) curves that spread out from one point like a fan of forecast paths and run off the right edge, crossed by a faint lattice of thin sky blue (#56b4e9) and near-white lines with very small dots at the crossings. The line-work fades smoothly to black toward the left. No text, no letters, no numbers, no axes labels, no logos, no watermark. | 2026-11-21 |
| `midnight/section.jpg` | `google/nano-banana-2.1` | Abstract minimalist presentation section divider background, 16:9. Pure black #000000 ground: the black background fills the entire image to every edge, no white border, no frame, no margin of another colour. Hairline luminous line-work with a very soft glow. The top 65 percent of the image is completely empty pure black with nothing in it. Only in the bottom 35 percent: a wide band of thin near-white contour lines, like the level lines of a probability density seen as a landscape, that runs across the full width and off the bottom edge, with three contour lines in warm orange (#ff9a52) and two in sky blue (#56b4e9). The line-work fades smoothly to black toward the top. No text, no letters, no numbers, no logos, no watermark. | 2026-11-21 |
| `midnight/content.jpg` | `google/nano-banana-2.1` | Abstract minimalist dark background texture for a presentation content slide, 16:9. Pure black #000000 ground: the black background fills the entire image to every edge, no white border, no frame, no margin of another colour. Almost the whole image is completely empty pure black. Only in a small area at the bottom-right corner, about one tenth of the image width: a few very faint dim hairline arcs, like the corner of a fine lattice of data points, in low-brightness grey with one arc in muted warm orange (#ff9a52) and one in muted sky blue (#56b4e9). Very low contrast, barely visible, fading to black. No text, no letters, no numbers, no logos, no watermark. | 2026-11-21 |
| `light/cover.jpg` | `google/nano-banana-2.1` | Abstract minimalist presentation cover background, 16:9. Flat very light grey #f5f5f7 ground: the light grey background fills the entire image to every edge, no border, no frame, no shadow, no gradient, no paper texture. Fine crisp hairline line-work, flat, no glow. The left 60 percent of the image is completely empty flat light grey with nothing in it. Only in the right 40 percent: a posterior fan chart drawn as many thin deep blue (#0072b2) curves that spread out from one point like a fan of forecast paths and run off the right edge, with three of the curves in vermilion orange (#d55e00), crossed by a faint lattice of thin pale grey lines with very small dots at the crossings. The line-work fades smoothly into the light grey toward the left. No text, no letters, no numbers, no axes labels, no logos, no watermark. | 2026-11-21 |
| `light/section.jpg` | `google/nano-banana-2.1` | Abstract minimalist presentation section divider background, 16:9. Flat very light grey #f5f5f7 ground: the light grey background fills the entire image to every edge, no border, no frame, no shadow, no gradient, no paper texture. Fine crisp hairline line-work, flat, no glow. The top 65 percent of the image is completely empty flat light grey with nothing in it. Only in the bottom 35 percent: a wide band of thin mid-grey contour lines, like the level lines of a probability density seen as a landscape, that runs across the full width and off the bottom edge, with three contour lines in deep blue (#0072b2) and two in vermilion orange (#d55e00). The line-work fades smoothly into the light grey toward the top. No text, no letters, no numbers, no logos, no watermark. | 2026-11-21 |
| `light/content.jpg` | `google/nano-banana-2.1` | Abstract minimalist light background texture for a presentation content slide, 16:9. Flat very light grey #f5f5f7 ground: the light grey background fills the entire image to every edge, no border, no frame, no shadow, no gradient, no paper texture. Almost the whole image is completely empty flat light grey. Only in a small area at the bottom-right corner, about one tenth of the image width: a few very faint thin hairline arcs, like the corner of a fine lattice of data points, in pale grey with one arc in pale blue (#0072b2 at low opacity) and one in pale orange (#d55e00 at low opacity). Very low contrast, barely visible, fading into the light grey. No text, no letters, no numbers, no logos, no watermark. | 2026-11-21 |

## Changes after generation

These steps were applied to each generated file with Pillow and NumPy:

1. Crop to 16:9 from the centre (2731x1536 pixels). Change the size to 1920x1080 pixels with the LANCZOS filter.
2. Make the ground exact.
   - Midnight: set pixels with a brightness below 10 of 255 to pure black `#000000`. Use a smooth ramp from 10 to 30 to keep the glow smooth.
   - Light: find the most common colour of the generated file and move it to `#f5f5f7`. Set pixels that differ from the ground by less than 6 of 255 to the ground. Use a smooth ramp from 6 to 22 to keep the line edges smooth.
3. Keep the art inside its safe area with a smooth mask, so that text on the slide stays clear.
   - Cover: no art left of x = 1150. Full art from x = 1380.
   - Section: no art above y = 700. Full art from y = 840.
   - Content: art only in the bottom-right corner, from x = 1560 and y = 800, at 90 percent strength.
4. Save as baseline JPEG, quality 80, with no chroma subsampling and no metadata. PowerPoint does not read WebP files.

## Safe areas

The built-in layouts put text and charts in these areas of a 1920x1080 slide:

| Slide | Area that the art keeps clear |
| --- | --- |
| Cover | x from 0 to 1150 |
| Section | y from 0 to 700 |
| Content | The title band (y from 54 to 190), the body (x from 96 to 1824, y from 220 to 970) and the footer band (y from 1000 to 1050), apart from a faint corner texture |
