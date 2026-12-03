# F0.2 R5 — kiểm tra tĩnh khi robot ngoài khu vực bản đồ

Ngày 21/11/2026. R5 là `ubuntu@10.11.57.175`, namespace `/robot5`, CycloneDDS/domain 0 trên TB4 2.0.3. Người vận hành xác nhận R5 hiện **ngoài khu vực thí nghiệm đã quét**; vì thế không phát goal, không cấp initial pose giả trên map và không đánh dấu AMCL localization PASS.

## Kết quả và nguyên nhân đã khoanh vùng

- Trong phép đo 22 s khi không chạy Nav2, `/robot5/odom` và cạnh `odom→base_link` trên `/robot5/tf` đều **0 mẫu**, kể cả khi đăng ký bằng QoS reliable và best effort; LiDAR có 173 mẫu. Đây là đường đầu ra của `create3_repub` hệ thống. Cấu hình QoS publisher/subscriber tương thích và tiến trình tồn tại, nhưng bằng chứng hiện tại **chưa chỉ ra vì sao tiến trình ngừng phát**. Không sửa hoặc khởi động lại dịch vụ hệ thống.
- Phép đo trước đó trên Create 3 raw, không chạy Nav2, cho `/robot5/_do_not_use/odom` 1222 mẫu, TF odom raw 1225 mẫu trong 65 s; gap lớn nhất đều 0,20 s; scan 508 mẫu. Điều này tách lỗi phát lại khỏi cảm biến/odometry gốc.
- Đã sửa `tools/f0_2_r5_domain_bridge.py` **chỉ cho R5**: đọc odom và TF raw từ domain 0, nhận TF của `robot_state_publisher` nhưng lọc cạnh odom trùng, gom toàn bộ static TF, chuyển scan/odom/TF sang domain 35 của DPGR. Không chuyển topic lệnh vận tốc hoặc action; cầu này không thể tự làm robot di chuyển. SHA-256 trên host và R5 cùng là `01516c9669ad64415a2030e8d24457520fdbfa485069d75033164289296b972f`.
- Thử tĩnh domain 35 trong 60,023 s: odom reliable/best effort **1200 mẫu mỗi luồng**, TF `odom→base_link` **1199 mẫu**, scan **470 mẫu**; gap lớn nhất lần lượt **0,110 s**, **0,104 s**, **0,145 s**, và **0 gap >2 s**. Cầu ghi raw odom 1237, raw TF 1238, TF khác 655, static TF 1, scan 513 trong vòng đời ước 62 s. Bằng chứng trên host: `evidence/f0_2_r5_raw_domain_audit_20261121.json`; trên R5: `~/DPGR_TB4/logs/f0/r5_raw_domain_audit/result.json` và `bridge.log`.

## Trạng thái checkpoint

- **PASS phần dữ liệu đầu vào định vị tĩnh:** Create 3 raw → cầu riêng DPGR → odom/TF/scan domain 35 liên tục 60 s. Bản map YAML/PGM đã được kiểm hash với host ở lượt trước.
- **CHƯA PASS AMCL trên map, Nav2 goal và F0.2 R5 tổng thể:** robot hiện ngoài vùng map; cần đưa vào vùng đã quét, cấp initial pose gần đúng đúng tọa độ thực, kiểm map→odom→base_link và covariance/tuổi pose khi đứng yên. Sau đó mới thử goal ngắn với người quan sát. Nếu dùng domain 35 cho goal, phải thiết kế/kiểm thử cầu lệnh có giám sát và watchdog riêng; cầu hiện tại cố ý chỉ chuyển cảm biến.
- Không còn tiến trình bridge/localization/Nav2 thử nghiệm chạy sau khi đo. Không sửa gì ngoài `~/DPGR_TB4/` trên R5; R1–R4 và cấu hình Nav2 của chúng không đổi.

Khi R5 trở lại khu vực map: kiểm lại `/robot5/_do_not_use/odom`, scan, TF raw; khởi chạy cầu R5; thử AMCL trên domain 35 với initial pose thực; kiểm ổn định ít nhất 60 s cả khi Nav2 active. Chỉ khi các cổng này đạt mới xem xét lệnh di chuyển và đánh dấu F0.2 cho R5.
