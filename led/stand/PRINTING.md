# Printing the LED stand — Alza black PETG

Part: `stand.stl` (74 × 70 × 40 mm, about 12 cm³, so about 15 g of filament).
Slicer: Bambu Studio. A 0.4 mm nozzle is assumed.

## Filament

ALZA-BLACK-PETG, 1.75 mm. Manufacturer limits:

| | |
| --- | --- |
| Nozzle | **max 260 °C** |
| Build plate | **max 90 °C** |
| Print speed | **40–60 mm/s, max 60 mm/s** |

The speed limit is the one that matters: Bambu's Generic PETG / Standard process
prints several times faster, so every print speed below is capped.

- **Dry it** if the spool has been open for weeks: 65 °C for 4–6 h in a dryer or the
  heated bed under a box. Wet PETG strings, pops and gives weak, rough layers.
- In Bambu Studio, pick **Generic PETG** as the filament profile, change the
  temperatures and speeds below, and save it as a user preset named
  `ALZA-BLACK-PETG` so the next print starts from it.

## Plate and adhesion

| Plate | What to do |
| --- | --- |
| Textured PEI | Best choice. Print directly, wipe it with IPA first. |
| Smooth PEI / Cool plate | **Put on a thin layer of glue stick first.** PETG can bond to smooth PEI so hard that it tears pieces out of the plate. |

No brim is needed: the feet are rounded and PETG hardly warps.

## Orientation

Import the STL **as it is**: the feet and middle plate lie flat on the bed and
the posts stand up. **No supports.** The only overhangs are:

- the tops of the two USB windows in the ribs (15 mm bridges),
- the tops of the two horizontal Ø2.5 mm panel screw holes.

Both print fine as bridges.

## Settings

Start from the **0.20 mm Standard** process and change these:

| Setting | Value | Why |
| --- | --- | --- |
| Nozzle temperature | 240 °C (first layer 245 °C) | well under the 260 °C max; slow printing needs less heat |
| Bed temperature | 80 °C (first layer 80 °C) | under the 90 °C max |
| First layer speed | 30 mm/s | |
| Outer wall speed | 40 mm/s | cleaner screw holes, less stringing |
| Inner wall, infill, top/bottom speed | 60 mm/s | the filament's max |
| Bridge speed | 30 mm/s | |
| Travel speed | unchanged | not printing, so the cap doesn't apply |
| Layer height | 0.20 mm | |
| Wall loops | **4** | the 2 mm posts and the 2.5 mm ribs print almost solid, and screws bite into wall plastic, not infill |
| Top / bottom shell layers | 5 / 4 | the base is only 3 mm |
| Sparse infill | 40 %, gyroid | |
| Part cooling fan | 30–50 %, 100 % for bridges | more cooling makes PETG layers bond poorly |
| Seam position | Back | keeps the seam off the panel side of the posts |
| X-Y hole compensation | 0.1 mm | PETG holes come out undersized |
| Elephant foot compensation | 0.15 mm | keeps the bottom of the Nano holes open |
| Supports | Off | |

## After printing

- **Check the holes.** Small holes in PETG often come out a little tight.
  - The Ø1.5 mm Nano holes take **M2 self-tapping screws** (or M2 machine screws
    that cut their own thread). The standoffs give about 5 mm of thread.
  - The Ø2.5 mm panel holes take **M3 self-tapping screws**, or M2.5 screws with
    a nut behind the post. There is room for the nut between the two ribs.
  - If a hole is too tight, open it with a drill bit turned by hand
    (1.5 mm and 2.5 mm). Don't force the screw, or the 2 mm post can crack.
- Drive screws by hand and **stop as soon as they are snug.** PETG gives a little
  and stripped holes don't hold again.
- Strings: a quick pass with a heat gun or lighter removes them; trim the rest.

## Troubleshooting

| Problem | Fix |
| --- | --- |
| Lots of stringing | Dry the filament; lower the nozzle temperature to 235 °C; more retraction (0.8 → 1.2 mm on a direct drive) |
| Part doesn't stick | Clean the plate with IPA; raise the bed to 85 °C; check the first-layer height |
| Layers split, post snaps easily | Raise the nozzle temperature to 250 °C (never over 260 °C); reduce the fan to 30 % |
| Blobs and a rough surface | Wet filament; dry it |
| Holes too small | Raise X-Y hole compensation to 0.15 mm, or drill them out |

## Changing the model

Edit the constants at the top of `stand.py`, then run:

```sh
pip install manifold3d numpy matplotlib
python3 stand.py      # rewrites stand.stl and preview.png
```
