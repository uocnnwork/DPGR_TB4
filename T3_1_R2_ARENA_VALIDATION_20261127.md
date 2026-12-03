# T3.1 — đối chiếu vùng `map_r1` với R2, 27/11/2026

Đây là phép thử **một robot có giám sát**, không phải run di chuyển ngẫu nhiên năm robot. Người vận hành báo R2 ở gần (−3,5; 4), cùng hướng lên mốc (−7; 12) như các robot trước, và xác nhận đây là quy ước hướng khởi tạo cho các lượt sau. Góc của mỗi robot được suy ra từ vị trí riêng, không sao chép một số yaw cố định. Người vận hành xác nhận quan sát trực tiếp, rời dock, có thể dừng khẩn cấp. Sau goal, người vận hành xác nhận R2 đi trên sàn trống, không chạm vật cản/không vượt ranh giới dự kiến và bốn cạnh đa giác đúng vùng sàn muốn sử dụng.

## Cổng trước khi di chuyển

- Map trên R2 trùng SHA-256 của `maps/map_r1.yaml/.pgm` ở máy chủ; đồng hồ NTP đồng bộ. Trước khi bật localization, scan và odom mới; thiếu `map→odom` là đúng dự kiến.
- Bật localization trên `map_r1`, cấp initial pose ước lượng (−3,5; 4; 1,983 rad). TF ổn định gần (−3,672; 3,976; 1,995 rad), scan/odom/TF đều mới; covariance xy từ AMCL là 0,408 m² (< ngưỡng 0,5 m²).
- Khi Nav2 active, audit 12 s không có gap >1 s ở scan/odom/TF. Điểm đích (−3,796; 4,249) và đoạn thẳng từ pose tới đích đều hợp lệ theo polygon, footprint + margin và occupancy map. `ComputePathToPose` trả đường dài 0,292 m với 10 điểm; kiểm nội suy mỗi ≤0,02 m thấy 0 điểm không an toàn.

## Goal và kiểm sau goal

| Mục | Kết quả |
| --- | --- |
| Goal Nav2 | SUCCESS sau 9,15 s; đích (−3,796; 4,249; 1,995 rad) |
| Pose TF sau goal | (−3,814; 4,187; 1,977 rad), dịch khoảng 0,254 m từ pose trước goal |
| Covariance xy sau goal | 0,384 m² |
| Audit 30 s trong/lân cận goal | 232 scan, 583 odom, 235 `map→odom`, 586 `odom→base_link`; không gap >1 s |
| Quan sát hiện trường | Người vận hành xác nhận đi trên sàn trống, không va chạm/vượt ranh giới |

Sau đó chỉ tính đường, **không cho R2 đi tiếp**, từ pose sau goal tới bốn điểm hợp lệ cách cạnh tương ứng khoảng 0,7 m:

| Cạnh | Đích gần cạnh (m) | Đường Nav2 (m) | Điểm kiểm không an toàn |
| ---: | --- | ---: | ---: |
| 1 | (−1,805; 0,176) | 4,524 | 0 |
| 2 | (−3,136; 5,708) | 1,756 | 0 |
| 3 | (−6,865; 10,600) | 7,124 | 0 |
| 4 | (−5,619; 5,052) | 1,958 | 0 |

Mỗi đường được kiểm ở tối đa 0,02 m giữa các điểm planner, với cùng điều kiện an toàn như agent. Cả bốn request `ComputePathToPose` thành công. Nav2 và localization thử đã được dừng, kiểm không còn tiến trình liên quan. Log ROS gốc sao chép từ R2 vào `evidence/t31_r2_arena_20261127/`.

**Kết luận giới hạn:** người vận hành đã duyệt hình dạng vùng và một goal R2 an toàn; bốn đường tới gần biên hợp lệ theo map. Đây chưa chứng minh mọi đường Nav2 tương lai đều nằm trong đa giác; agent vẫn giám sát pose để hủy goal nếu ra vùng an toàn. Cần xác nhận footprint và vật cản mới tại hiện trường, kiểm pose đầu lượt của mỗi robot. R1/R5 ở log cũ quá sát mép; R3 cần đo covariance lại, R5 cần xử lý gap odom/TF trước goal. T3.1 tổng thể vẫn mở.
