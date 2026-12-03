#!/usr/bin/env python3
"""Derive a conservative *review-only* rectangle from the saved occupancy map.

This never edits config/arena.yaml or enables motion. A person must check the
floor and robot footprint before promoting this candidate to the runtime arena.
"""
from pathlib import Path
import hashlib
import json
import cv2
import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
MAP_YAML = ROOT / 'maps/map_official.yaml'
OUT = ROOT / 'evidence/f0_2_r2_map_20261120'


def largest_rectangle(mask):
    heights = np.zeros(mask.shape[1], dtype=int)
    best = (0, None)
    for y, row in enumerate(mask):
        heights = np.where(row, heights + 1, 0)
        stack = []
        for x in range(len(heights) + 1):
            h = int(heights[x]) if x < len(heights) else 0
            start = x
            while stack and stack[-1][1] > h:
                left, old_h = stack.pop()
                area = old_h * (x - left)
                if area > best[0]:
                    best = (area, (left, y - old_h + 1, x - 1, y))
                start = left
            if not stack or stack[-1][1] < h:
                stack.append((start, h))
    return best


def main():
    spec = yaml.safe_load(MAP_YAML.read_text())
    image_path = MAP_YAML.parent / spec['image']
    img = cv2.imread(str(image_path), cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise RuntimeError('map image missing')
    # Trinary PGM from map_saver: free=254, unknown=205, occupied=0.
    n, labels, stats, _ = cv2.connectedComponentsWithStats((img >= 250).astype(np.uint8), 8)
    main_id = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    free = (labels == main_id).astype(np.uint8)
    clearance_m = 0.60
    radius_px = int(np.ceil(clearance_m / spec['resolution']))
    eroded = cv2.erode(free, cv2.getStructuringElement(cv2.MORPH_ELLIPSE,
                         (2 * radius_px + 1, 2 * radius_px + 1)))
    ys, xs = np.where(free)
    angle = cv2.minAreaRect(np.column_stack([xs, ys]).astype(np.float32))[2]
    center = (img.shape[1] / 2, img.shape[0] / 2)
    matrix = cv2.getRotationMatrix2D(center, angle, 1)
    matrix[:, 2] += [80, 80]
    rotated = cv2.warpAffine(eroded, matrix, (420, 420), flags=cv2.INTER_NEAREST)
    _, box = largest_rectangle(rotated)
    if box is None:
        raise RuntimeError('no interior rectangle found')
    x1, y1, x2, y2 = box
    # Half-pixel inset avoids touching the boundary of the eroded region.
    corners_rot = np.array([[x1 + .5, y1 + .5], [x2 - .5, y1 + .5],
                            [x2 - .5, y2 - .5], [x1 + .5, y2 - .5]], dtype=np.float32)
    inv = cv2.invertAffineTransform(matrix)
    corners_px = cv2.transform(corners_rot[None], inv)[0]
    x0, y0 = spec['origin'][:2]
    polygon = [[round(float(x0 + x * spec['resolution']), 3),
                round(float(y0 + (img.shape[0] - 1 - y) * spec['resolution']), 3)]
               for x, y in corners_px]
    overlay = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
    cv2.polylines(overlay, [np.round(corners_px).astype(np.int32)], True,
                  (0, 0, 255), 2)
    OUT.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(OUT / 'arena_candidate_preview.png'), cv2.resize(overlay,
                (img.shape[1] * 3, img.shape[0] * 3), interpolation=cv2.INTER_NEAREST))
    result = {
        'status': 'candidate_only_operator_review_required',
        'map_sha256': hashlib.sha256(image_path.read_bytes()).hexdigest(),
        'frame_id': 'map', 'clearance_from_nonfree_m': clearance_m,
        'polygon_m': polygon,
        'rectangle_area_m2': round((x2 - x1) * (y2 - y1) * spec['resolution'] ** 2, 2),
        'warning': 'Not a surveyed arena; do not copy into config/arena.yaml before checking the floor, obstacles and TB4 footprint.',
    }
    (OUT / 'arena_candidate.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
