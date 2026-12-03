# F3.1 — waypoint tự chọn trên R2, 27/11/2026

## Phạm vi và cấu hình

Chỉ thử R2 (`10.11.57.172`) trong map chính `map_r1`, có người quan sát và khả năng dừng khẩn cấp theo xác nhận của người vận hành. Không bật WFD, sinh nhu cầu hay đổi vai. Dùng ROS domain 32/FastDDS, profile Nav2 riêng R2 có giới hạn tốc độ tuyến tính 0,05 m/s. Cấu hình run ở `runs/f31-r2-short-20261127/config/`: waypoint cách pose hiện tại 0,30–0,35 m, thời lượng 58 s, nghỉ 60 s sau waypoint, timeout 55 s. Cấu hình này chỉ là smoke F3.1, không thay `config/runtime.yaml` mặc định cho run nghiên cứu.

## Thay đổi và cổng an toàn

- `Arena.sample_near` chọn waypoint cục bộ, lệch tối đa 60° so với hướng hiện tại; cả đoạn thẳng ứng viên và mọi điểm của đường Nav2 trả về đều phải nằm trong đa giác đã duyệt và trong ô map trống với khoảng hở robot 0,175 m + biên 0,15 m. Goal yaw theo hướng tới waypoint để tránh quay xa không cần thiết.
- AMCL cung cấp độ bất định x+y; TF mới `map→odom→base_link` cung cấp pose liên tục. Nếu thiếu TF, AMCL covariance quá 0,5 m² hoặc quá cũ, pose ra ngoài arena, planner không trả đường an toàn, agent HOLD/hủy goal. Dịch vụ `request_nomotion_update` làm mới AMCL khi robot đứng yên lâu. Trước thử đã kiểm scan/odom/TF với Nav2 active, không có gap >1 s trong cửa sổ 12 s.
- Agent xác minh planner trước `NavigateToPose`; sau thời hạn hoặc khi dừng run thì hủy goal do chính nó tạo. Mã và kiểm tra cấu hình được kiểm bằng 9 test cục bộ (`tests.test_f0`, `tests.test_map_r1_arena`) và compileall.

## Thử và kết quả

Lượt đầu `f31-r2-short-20261127` phát hiện AMCL không phát pose đủ thường xuyên khi đang chạy: goal bị hủy sau khoảng 2 s dù TF/odom vẫn mới. Log heartbeat đồng thời gặp kiểu `numpy.bool_` không ghi được JSON. Đã sửa bằng cách lấy pose liên tục từ TF và ép kết quả cổng pose thành `bool` Python.

Lượt thứ hai `f31-r2-short-retry-20261127` giữ goal hoạt động nhưng chọn một đích phía sau/lệch hướng với yaw ngẫu nhiên; Nav2 báo không tiến triển, agent hủy ở timeout. Vì vậy waypoint được giới hạn trong cung trước mặt và yaw theo hướng di chuyển.

Lượt cuối **`f31-r2-forward-20261127` PASS chức năng**: agent chọn waypoint `(-3,427; 4,612)`, planner xác minh đường 13 điểm dài 0,359 m, Nav2 nhận goal và trả `STATUS_SUCCEEDED=4` sau khoảng 9,3 s. Pose TF trước ở khoảng `(-3,544; 4,292)` và sau ở `(-3,434; 4,577)`, dịch khoảng 0,307 m; sai số vị trí cuối so với goal khoảng 0,036 m. Scan, odom và hai cạnh TF tiếp tục có mẫu, không có gap >1 s trong audit 12 s khi di chuyển; audit cuối cho drift đứng yên 0 m trong ba mẫu. Run tự kết thúc sau 58 s, ghi `AGENT_STOPPED`, có 11 heartbeat và không có lỗi telemetry. HOLD duy nhất là lúc mới khởi động, trước khi AMCL cung cấp pose; sau đó không có HOLD do mất pose. Localization/Nav2 thử đã dừng sạch sau khi thu log.

Log gốc được sao chép về `runs/f31-r2-short-20261127/evidence/R2/{events,metrics}.jsonl`, `manifest.json` và `evidence/nav2.log`. SHA-256 của `events.jsonl`: `da6f7961441d257903777259349dfc937289b0df864eea03e486179a00e0cecf`; `metrics.jsonl`: `0163c67c6d4955ed0e962529f96857f7a96c7016c126ac3c657dea81747cd90f`.

Sau PASS R2, đã đồng bộ riêng mã vào `~/DPGR_TB4/src/DPGR_TB4` của R1–R5 và `colcon build --packages-select dpgr_tb4` trên từng robot; import package đạt cả năm. SHA-256 `agent.py` giống nhau trên cả năm: `611cfd07eebd21aa410196cdf476a224788039585a33e9c46c534f265d54c29c`; `motion.py`: `3426cd9cb4c5de5a24015016e3775db388feda298ed7b18cc93458c8a456b518`. R4/R5 có cảnh báo nhận dạng gói `catkin_pkg.package` từ colcon nhưng build kết thúc exit 0 và import thành công; không coi cảnh báo này là bằng chứng chạy Nav2. Không gửi goal tới R1/R3/R4/R5 trong bước đồng bộ.

## Phạm vi PASS

F3.1 đã có mã và bằng chứng một robot tự chọn, xác minh đường, đi tới waypoint rồi dừng. Chưa chứng minh chạy đồng thời năm robot, tránh nhau, WFD cùng lúc di chuyển, hay tối ưu nhu cầu/vùng phủ (F3.3). T3.1 và Gate 3 vẫn mở vì R3 cần kiểm covariance và R5 còn gap odom/TF khi Nav2 active.
