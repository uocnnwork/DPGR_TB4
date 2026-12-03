# Kiểm lại đồng thời odom và scan của R5 cho T3.1 — 28/11/2026

Người vận hành thấy `ros2 topic echo /robot5/odom` và `/robot5/scan` chạy đồng thời. Kiểm tra qua SSH xác nhận `turtlebot4.service` active, `/robot5/odom` có publisher `create3_repub`, `/robot5/_do_not_use/odom` có publisher `robot_state` từ Create 3 và `create3_repub` đang subscribe. `zenoh-bridge.service` inactive như trạng thái đã trả về sau lượt chẩn đoán trước. Không bật WFD, không bật Nav2, không phát lệnh vận tốc hoặc goal. Camera R5 đã được người vận hành rút; log OAK-D báo không tìm thấy thiết bị, nhưng chưa có bằng chứng cho thấy đây là nguyên nhân của gap odom.

Hai trình audit ROS được chạy **cùng lúc trong mỗi cửa sổ 60 s**, nên phép đo trực tiếp trả lời câu hỏi liệu odom và scan có thể phát đồng thời hay không. Kết quả:

| Cửa sổ | Scan | Odom phát lại | TF odom→base_link phát lại | Odom gốc Create 3 |
|---|---:|---:|---:|---:|
| 1 (60 s) | 470 mẫu; gap lớn nhất 0,141 s | 901 mẫu; gap lớn nhất 9,136 s; 2 gap >2 s | 912 mẫu; gap lớn nhất 8,942 s; 2 gap >2 s | 742 mẫu; mẫu đầu sau 20,597 s |
| 2 (60 s, sau ổn định) | 469 mẫu; gap lớn nhất 0,144 s | 846 mẫu; gap lớn nhất 14,155 s; 1 gap >2 s | 849 mẫu; gap lớn nhất 13,965 s; 1 gap >2 s | 660 mẫu; mẫu đầu sau 24,925 s |

Trong cửa sổ 2, subscriber Reliable và Best Effort của `/robot5/odom` cùng ghi gap 14,155/14,156 s; cả hai kiểu subscribe TF cũng cùng ghi gap 13,965 s. Vì vậy hiện tượng không giải thích được bằng việc chỉ chọn sai QoS ở trình audit. Scan vẫn đều khoảng 8 Hz. Các khoảng mất odom/TF có thể bị bỏ qua khi chỉ chạy `ros2 topic echo` trong thời gian ngắn hoặc nhìn thấy mẫu xuất hiện mà không đo độ dài khoảng trống giữa các mẫu.

`map→odom` không có mẫu vì localization chưa được bật trong bước kiểm nền. T3.1 đòi hỏi scan, odom, TF liên tục khi localization **và** Nav2 active, cộng với AMCL covariance đạt ngưỡng rồi mới gửi goal ngắn. R5 chưa đạt ngay ở bước nền, nên **không gửi goal**. Kết luận hiện tại là đường odometry/TF từ Create 3 tới ROS của R5 xuất hiện nhưng mất tính liên tục; nguyên nhân gốc ở Create 3, đường bridge hoặc `create3_repub` vẫn cần phân biệt bằng phép đo có timestamp trên cùng khoảng ngắt. Không nên kết luận camera hay QoS là nguyên nhân khi chưa có bằng chứng.

JSON gốc đã chép về `runs/r5_t31_recheck_20261128b/` gồm `dpgr-r5-stream-20261128.json`, `dpgr-r5-upstream-20261128.json`, `dpgr-r5-qos-repeat-20261128.json` và `dpgr-r5-upstream-repeat-20261128.json`.
