#!/usr/bin/env python3
"""Render the saved map with metric axes and the review-only arena candidate."""
import json
from pathlib import Path
import cv2
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = yaml.safe_load((ROOT / 'maps/map_official.yaml').read_text())
img = cv2.imread(str(ROOT / 'maps' / spec['image']), cv2.IMREAD_GRAYSCALE)
candidate = json.loads((ROOT / 'evidence/f0_2_r2_map_20261120/arena_candidate.json').read_text())
res = spec['resolution']
x0, y0 = spec['origin'][:2]
extent = [x0, x0 + img.shape[1] * res, y0, y0 + img.shape[0] * res]
fig, ax = plt.subplots(figsize=(12, 10))
ax.imshow(np.flipud(img), cmap='gray', vmin=0, vmax=255,
          origin='lower', extent=extent, interpolation='nearest')
poly = np.asarray(candidate['polygon_m'] + candidate['polygon_m'][:1])
ax.plot(poly[:, 0], poly[:, 1], color='red', linewidth=1.8,
        label='Vùng ứng viên — chưa duyệt cho di chuyển')
ax.set_xticks(np.arange(np.floor(extent[0]), np.ceil(extent[1]) + 1, 1))
ax.set_yticks(np.arange(np.floor(extent[2]), np.ceil(extent[3]) + 1, 1))
ax.grid(color='dodgerblue', alpha=0.27, linewidth=0.7)
ax.set_xlabel('x trong frame map (m)')
ax.set_ylabel('y trong frame map (m)')
ax.set_title('Map R2: trục tọa độ cho việc đặt initial pose')
ax.legend(loc='upper left')
ax.set_aspect('equal')
fig.tight_layout()
out = ROOT / 'evidence/f0_2_r2_map_20261120/map_coordinates.png'
fig.savefig(out, dpi=180)
print(out)
