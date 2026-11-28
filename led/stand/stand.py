"""TraktorPad LED stand: holds the 8x32 panel upright and carries the Arduino Nano.

    pip install manifold3d numpy matplotlib
    python3 stand.py            # writes stand.stl and preview.png next to this file

Coordinates: X along the panel, Y front (-) to back (+), Z up, table at Z = 0.
The panel's back face lies on the centre plane Y = 0 and is screwed with short
horizontal screws into the two posts. The Nano sits behind the panel on the back
half of the middle plate, its long side along the panel, on short standoffs.
Both posts have a window in their ribs so a USB plug fits from either end.

FIXED dimensions come from measured parts; the others are guesses for strength
and can be changed freely.
"""

from pathlib import Path

import numpy as np
from manifold3d import CrossSection, Manifold, set_circular_segments

set_circular_segments(96)

# --- fixed (measured) ---------------------------------------------------------
POST_SPACING = 64.0      # centre to centre of the two panel screw holes (X)
PANEL_HOLE_D = 2.5       # panel screw holes
PANEL_HOLE_Z = 11.0      # hole centre above the top of the base
TAB_T = 2.0              # post thickness at the screw hole (short screws)
BASE_T = 3.0             # base / middle plate thickness
NANO_HOLE_D = 1.5        # Nano mounting holes
NANO_HOLES_X = 41.0      # Nano hole spacing along the panel
NANO_HOLES_Y = 10.5      # Nano hole spacing front to back

# --- chosen (adjust freely) ---------------------------------------------------
FOOT_W = 10.0            # foot and post width (X)
FOOT_L = 70.0            # foot length front to back (Y), sets tip-over resistance
POST_TOP = 40.0          # post height above the table (~half the 64 mm panel)
PLATE_Y = (0.0, 24.0)    # middle plate, front and back edge (Y); behind the panel
NANO_Y = 10.0            # Nano centre (Y); the 18 mm wide board spans Y 1..19
STANDOFF_H = 2.0         # lifts the Nano so pins and the USB plug clear the base
STANDOFF_D = 4.5
USB_WINDOW_Y = (3.0, 18.0)   # opening in the ribs for the USB plug (Y range)
USB_WINDOW_TOP = 16.0        # ... and its top (Z)
RIB_T = 2.5              # gusset rib thickness; two per post, either side of the hole
RIB_TOP = 34.0           # where the ribs meet the back of the post (Z)
RIB_END = 32.0           # where the ribs meet the foot (Y)


def extrude_xz(cs, y0, depth):
    """Profile drawn in (X, Z), extruded along +Y from y0."""
    return Manifold.extrude(cs, depth).rotate((90, 0, 0)).translate((0, y0 + depth, 0))


def extrude_yz(cs, x0, width):
    """Profile drawn in (Y, Z), extruded along +X from x0."""
    return Manifold.extrude(cs, width).rotate((90, 0, 90)).translate((x0, 0, 0))


def foot(xc):
    r = FOOT_W / 2
    end = FOOT_L / 2 - r
    c = CrossSection.circle(r)
    outline = CrossSection.batch_hull([c.translate((xc, -end)), c.translate((xc, end))])
    return Manifold.extrude(outline, BASE_T)


def post(xc):
    r = FOOT_W / 2
    profile = (CrossSection.square((FOOT_W, POST_TOP - r)).translate((xc - r, 0))
               + CrossSection.circle(r).translate((xc, POST_TOP - r)))
    tab = extrude_xz(profile, 0, TAB_T)
    rib_profile = CrossSection([[(TAB_T - 0.01, 0), (RIB_END, 0),
                                 (RIB_END, BASE_T), (TAB_T - 0.01, RIB_TOP)]])
    ribs = (extrude_yz(rib_profile, xc - r, RIB_T)
            + extrude_yz(rib_profile, xc + r - RIB_T, RIB_T))
    return tab + ribs


def build():
    xs = (-POST_SPACING / 2, POST_SPACING / 2)
    plate_d = PLATE_Y[1] - PLATE_Y[0]
    body = Manifold.cube((POST_SPACING, plate_d, BASE_T)).translate(
        (-POST_SPACING / 2, PLATE_Y[0], 0))
    for xc in xs:
        body += foot(xc) + post(xc)
    nano_holes = [(sx * NANO_HOLES_X / 2, NANO_Y + sy * NANO_HOLES_Y / 2)
                  for sx in (-1, 1) for sy in (-1, 1)]
    for x, y in nano_holes:
        body += Manifold.cylinder(BASE_T + STANDOFF_H, STANDOFF_D / 2).translate((x, y, 0))

    # USB plug window through the ribs (the post face itself stays whole)
    wy0, wy1 = USB_WINDOW_Y
    for xc in xs:
        body -= Manifold.cube((FOOT_W + 2, wy1 - wy0, USB_WINDOW_TOP - BASE_T)).translate(
            (xc - FOOT_W / 2 - 1, wy0, BASE_T))

    hole_z = BASE_T + PANEL_HOLE_Z
    for xc in xs:
        body -= (Manifold.cylinder(TAB_T + 2, PANEL_HOLE_D / 2)
                 .rotate((-90, 0, 0)).translate((xc, -1, hole_z)))
    for x, y in nano_holes:
        body -= Manifold.cylinder(BASE_T + STANDOFF_H + 2, NANO_HOLE_D / 2).translate(
            (x, y, -1))
    return body


def write_stl(m, path):
    mesh = m.to_mesh()
    v = np.asarray(mesh.vert_properties)[:, :3]
    f = np.asarray(mesh.tri_verts)
    tri = v[f]
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-12
    rec = np.zeros(len(f), dtype=[("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
    rec["n"], rec["v"] = n, tri
    with open(path, "wb") as fh:
        fh.write(b"TraktorPad LED stand".ljust(80, b" "))
        fh.write(np.uint32(len(f)).tobytes())
        fh.write(rec.tobytes())


def write_preview(m, path):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection

    mesh = m.to_mesh()
    v = np.asarray(mesh.vert_properties)[:, :3]
    tri = v[np.asarray(mesh.tri_verts)]
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    n /= np.linalg.norm(n, axis=1, keepdims=True) + 1e-12
    light = np.array([-0.4, -0.7, 0.6]); light /= np.linalg.norm(light)
    shade = 0.35 + 0.65 * np.clip(n @ light, 0, 1)
    colors = np.c_[shade * 0.95, shade * 0.55, shade * 0.2, np.ones_like(shade)]

    fig = plt.figure(figsize=(12, 9))
    views = [(25, -60, "3/4 front"), (20, 130, "3/4 back"),
             (0, -90, "front"), (0, 0, "side")]
    for i, (elev, azim, title) in enumerate(views):
        ax = fig.add_subplot(2, 2, i + 1, projection="3d")
        ax.add_collection3d(Poly3DCollection(tri, facecolors=colors, edgecolor="none"))
        ax.set_xlim(-40, 40); ax.set_ylim(-40, 40); ax.set_zlim(0, 80)
        ax.set_box_aspect((1, 1, 1))
        ax.view_init(elev, azim)
        ax.set_title(title)
        ax.set_xlabel("X"); ax.set_ylabel("Y"); ax.set_zlabel("Z")
    fig.tight_layout()
    fig.savefig(path, dpi=90)


if __name__ == "__main__":
    here = Path(__file__).parent
    stand = build()
    assert stand.status().name == "NoError" and stand.genus() >= 0
    write_stl(stand, here / "stand.stl")
    write_preview(stand, here / "preview.png")
    lo, hi = stand.bounding_box()[:3], stand.bounding_box()[3:]
    print(f"stand.stl: {stand.num_tri()} triangles, "
          f"{hi[0]-lo[0]:.1f} x {hi[1]-lo[1]:.1f} x {hi[2]-lo[2]:.1f} mm, "
          f"{stand.volume()/1000:.1f} cm3, genus {stand.genus()}")
