"""Cut a cols x rows sprite sheet (transparent bg, touching figures) into separate poses using min-alpha seams."""
import numpy as np
from PIL import Image
from scipy import ndimage

def seam(cost, center, band):
    """Vertical seam (one x per row) in cost[h,w] within center±band, moving ≤1px per row; returns xs."""
    h, w = cost.shape
    lo, hi = max(0, center - band), min(w, center + band)
    c = cost[:, lo:hi].astype(np.float64) + np.abs(np.arange(lo, hi) - center)[None] * 0.02  # prefer the grid line
    acc = c.copy(); back = np.zeros(c.shape, int)
    for y in range(1, h):
        prev = np.stack([np.r_[np.inf, acc[y-1, :-1]], acc[y-1], np.r_[acc[y-1, 1:], np.inf]])
        k = prev.argmin(0); back[y] = k - 1; acc[y] += prev.min(0)
    xs = np.empty(h, int); xs[-1] = acc[-1].argmin()
    for y in range(h - 1, 0, -1): xs[y-1] = xs[y] + back[y, xs[y]]
    return xs + lo

def slice_sheet(path, cols=5, rows=4):
    a = np.array(Image.open(path).convert("RGBA")); al = a[..., 3].astype(float)
    H, W = al.shape
    hs = [np.zeros(W, int)] + [seam(al.T, round(H * r / rows), H // rows // 3) for r in range(1, rows)] + [np.full(W, H)]
    out = []
    yy = np.arange(H)[:, None]
    for r in range(rows):
        band = (yy >= hs[r][None]) & (yy < hs[r+1][None])
        cost = np.where(band, al, 0)
        vs = [np.zeros(H, int)] + [seam(cost, round(W * c / cols), W // cols // 3) for c in range(1, cols)] + [np.full(H, W)]
        xx = np.arange(W)[None]
        for c in range(cols):
            m = band & (xx >= vs[c][:, None]) & (xx < vs[c+1][:, None]) & (al > 16)
            lab, n = ndimage.label(m)
            if n:
                sizes = ndimage.sum(m, lab, range(1, n + 1))
                m = np.isin(lab, 1 + np.nonzero(sizes >= max(300, sizes.max() * 0.04))[0])  # drop neighbours' slivers
            ys, xs = np.nonzero(m)
            b = a.copy(); b[..., 3] = np.where(m, a[..., 3], 0)
            out.append(Image.fromarray(b[ys.min():ys.max()+1, xs.min():xs.max()+1]))
    return out

if __name__ == "__main__":
    import sys, pathlib
    dst = pathlib.Path(sys.argv[1]); dst.mkdir(exist_ok=True)
    i = 0
    for p in sys.argv[2:]:
        for im in slice_sheet(p):
            i += 1; im.save(dst / f"pose_{i:02d}.png", optimize=True)
    print(i, "poses")
