# R5 — kiểm tra lại trước thực nghiệm, 04/12/2026

Thử qua mạng quản trị `10.11.57.175`, không dùng WFD và không phát lệnh chuyển động. `turtlebot4.service` và `zenoh-bridge.service` đều hoạt động. Dữ liệu chi tiết và log trên R5 ở `~/DPGR_TB4/logs/r5_pre_experiment_20261204/`.

| Điều kiện đo | Thời lượng | Odom/TF phát lại: khoảng ngắt nội bộ lớn nhất | LiDAR: khoảng ngắt lớn nhất | Khoảng ngắt >2 s |
|---|---:|---:|---:|---:|
| Đứng yên, chưa bật định vị | 60,009 s | 0,070 / 0,069 s | 0,142 s | 0 |
| Định vị `map_r1`, chưa bật Nav2 | 60,001 s | 0,134 / 0,101 s | 0,144 s | 0 |
| Định vị và Nav2 cùng chạy, không đặt initial pose/goal | 60,004 s | 0,127 / 0,125 s | 0,146 s | 0 |

Trong cả ba lượt, topic odom/TF gốc Create 3 cũng có mẫu liên tục **sau khi subscriber bắt đầu nhận**; thời gian chờ mẫu đầu tiên lần lượt khoảng 5,3 s, 3,9 s và 21,3 s. Không gộp thời gian chờ mẫu đầu với khoảng ngắt trong một luồng đang nhận. Dữ liệu odom/TF phát lại đã có ngay từ đầu lượt đo, với tuổi mẫu lớn nhất của odom phát lại 0,061/0,085/0,205 s. Các phép đo này tốt hơn rõ rệt so với những lần trước có gap 9–22 s, nhưng chỉ chứng minh ba cửa sổ 60 s riêng lẻ, chưa chứng minh lỗi gián đoạn đã hết hẳn.

Nav2 và localization đều còn sống trong lúc đo; sau đó hai tiến trình thử được dừng, hai dịch vụ nền vẫn hoạt động. Do chưa đặt initial pose, Nav2 báo thiếu frame `map` trong costmap; đây **không phải** kết quả định vị/điều hướng hoàn chỉnh. Chưa xác minh AMCL covariance, pose đúng với vị trí thực, goal ngắn, dừng an toàn và duy trì liên tục trong lượt chạy dài. Vì vậy **T3.1 cho R5 vẫn mở**; chưa bật di chuyển tự động năm robot chỉ dựa trên phép đo này.

Người vận hành xác nhận R5 hiện **ở ngoài map** nhưng có thể thử chuyển động tại chỗ có giám sát. Công cụ `r5_attended_motion_probe.py` chỉ phát lệnh tiến 0,03 m/s tối đa 2 s, yêu cầu LiDAR/odom/TF mới và khoảng trống phía trước ≥0,9 m; khi xong hoặc mất dữ liệu thì phát lệnh dừng nhiều lần. Lượt đo hoàn thành 2,049 s, robot dịch 0,0576 m theo odom, khoảng trống cuối 3,024 m, vận tốc cuối báo 0. Scan/odom/TF có khoảng ngắt lớn nhất lần lượt 0,141/0,067/0,063 s trong toàn cửa sổ; không có gap >2 s. Log: `~/DPGR_TB4/logs/r5_pre_experiment_20261204/motion_probe.jsonl` trên R5.

Sau đó người vận hành đặt R5 trong map, ước lượng vị trí `(−2; 2)` và giữ hướng quy ước về `(−7; 12)`. Từ vị trí này, `map_r1` và đa giác an toàn cho phép đoạn đích ngắn. Đã đặt initial pose với yaw ≈2,034 rad; TF đứng yên hội tụ gần `(−2,0573; 1,9525; 2,015)`. Một mẫu AMCL sau yêu cầu cập nhật khi đứng yên có tổng phương sai x/y ≈0,374 m², dưới ngưỡng 0,5 m². AMCL không phát pose liên tục khi đứng yên, nhưng `map→odom→base_link` vẫn mới và ổn định; do đó không dùng riêng `amcl_pose` cũ để suy ra robot đã di chuyển.

Với định vị và Nav2 cùng chạy, cửa sổ 30,007 s có 0 gap >1 s ở scan, odom và hai cạnh TF; khoảng ngắt nội bộ lớn nhất lần lượt 0,143/0,097/0,180/0,092 s. Nav2 lập đường 11 điểm, dài 0,305 m, đã được kiểm toàn bộ nằm trong vùng an toàn tới đích `(−2,1862; 2,2234)`. Profile R5 giới hạn vận tốc tuyến tính 0,05 m/s. Goal có giám sát trả `STATUS_SUCCEEDED` sau 8,4 s. TF sau goal khoảng `(−2,2324; 2,1647; 1,8979)`: robot dịch ≈0,275 m so với trước goal và cách đích ≈0,075 m. Scan, odom, hai cạnh TF vẫn mới; pose đứng yên trong 6 mẫu sau goal. Người vận hành xác nhận R5 đã dừng. Log trên R5: `~/DPGR_TB4/logs/r5_map_recheck_20261204/goal.jsonl`, `after_pose.jsonl`, `localization.log`, `nav2.log`. Hai tiến trình thử đã được dừng; dịch vụ nền vẫn hoạt động.

**Kết luận:** R5 đạt phép thử định vị và goal Nav2 ngắn trên map ở lượt này; không tái hiện gap odom/TF từng gặp. Đây chưa chứng minh lỗi gián đoạn hiếm đã biến mất trong run dài. Trước thực nghiệm năm robot, vẫn cần kiểm lại pose đầu lượt, vật cản/ranh giới thực địa và bộ chốt dừng trên cả mạng; phép thử R5 riêng không thay thế các cổng đó.
