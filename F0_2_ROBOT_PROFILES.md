# F0.2 — khóa cấu hình Nav2 riêng theo robot

Không chọn `config/nav2_f0_2_short_goal.yaml` làm cấu hình mặc định cho nhiều robot. File này là bản nền lịch sử. Khi thử hoặc chạy DPGR, chọn **đúng file có hậu tố robot** và ghi SHA-256 vào manifest của lượt chạy. Các cấu hình R1/R4 được thêm ngày 27/11/2026; chỉ ghi trong thư mục project, không sửa ROS hệ thống.

| Robot | ROS / bản TB4 | Cấu hình dùng cho F0.2 | SHA-256 | Trạng thái |
|---|---|---|---|---|
| R1 | FastDDS, domain 32, TB4 2.0.2 | `config/nav2_f0_2_short_goal_r1.yaml` | `ff7f78016c7a3c53e74cf802385422dbfc2bfa0e472eb8583ae408ac20fa6c43` | Goal ngắn trên `map_r1` PASS 36,16 s |
| R2 | FastDDS, domain 32, TB4 2.0.2 | `config/nav2_f0_2_short_goal_r2.yaml` | `308c7e80e57b04e76963f119495fe1be3a353e7f20d5f06857c1969f097266f7` | Goal ngắn trên `map_r1` PASS 9,19 s |
| R3 | FastDDS, domain 32, TB4 2.0.2 | `config/nav2_f0_2_short_goal_r3.yaml` | `8ad908d00e3086c6c544c20b3e032a91c33f0247ee0a76479479b06fb9c08976` | Goal ngắn trên `map_r1` PASS 7,71 s; pin 27% lúc thử |
| R4 | CycloneDDS, domain 0, TB4 2.0.3 | `config/nav2_f0_2_short_goal_r4.yaml` | `040db99744a5935f5d585f73b1208131a03e4cf8b76a638e0e362e6815c77eea` | Goal ngắn trên `map_r1` PASS 7,76 s |
| R5 | CycloneDDS, domain 0, TB4 2.0.3 | `config/nav2_f0_2_short_goal_r5.yaml` | `759c23410e62e9b597a510f3b580c91e6951efdcf7c4b537b03461ad4dda3f01` | Nav2 bringup PASS sau sửa footprint; **goal chưa chạy**. Ngày 27/11, đường SLAM tạm qua cầu cảm biến domain 35 đã lưu được map khi đứng yên; chưa kiểm chuyển động. |

R1/R2/R3 dùng cấu hình riêng trên TB4 2.0.2; R4 dùng cấu hình và launch tối giản riêng trên TB4 2.0.3. R5 dùng mô hình hình tròn `robot_radius=0,175 m` với `CostCritic.consider_footprint=false`, do bản Nav2 trên R5 từ chối `consider_footprint=true` khi không có polygon footprint. Launch R1–R3 là `launch/nav2_f0_2_tb4.launch.py` (SHA-256 `a7d9b708a9af16ac9d128a497e18fe29afb67caf9d83a8443b14053ecb17e986`); launch R4 là `launch/nav2_f0_2_tb4_r4.launch.py` (SHA-256 `96ad5272c97e81433386966f00459a55f986ad12a478f9f7b1c1ab9b954b75b9`) và `launch/nav2_f0_2_navigation_r4.launch.py` (SHA-256 `ccc669d03f03e80a050a46ea90bf0645a0b1db1520f16a414e4142c21a4826fa`).

Riêng R5 còn có nhánh **chẩn đoán chưa PASS**: `launch/nav2_f0_2_tb4_r5.launch.py` (SHA-256 `9d2e72d83c0ea9a9847dd0d9edc272d8c437ea87de965aa90861fffead8f76ff`) gọi `launch/nav2_f0_2_navigation_r5.launch.py` (SHA-256 `ccc669d03f03e80a050a46ea90bf0645a0b1db1520f16a414e4142c21a4826fa`). Nó giữ các node điều hướng/an toàn và bỏ docking/waypoint follower không dùng; odom/TF vẫn gián đoạn khi Nav2 active nên chưa được dùng để chạy goal. Không sao chép hai launch này sang R2/R3.

Ngày 21/11, R5 được thêm **cầu dữ liệu chẩn đoán riêng** `tools/f0_2_r5_domain_bridge.py` (SHA-256 `01516c9669ad64415a2030e8d24457520fdbfa485069d75033164289296b972f`): đọc Create 3 raw từ domain 0 và cấp odom/TF/scan cho DPGR domain 35. Thử tĩnh 60 s đạt 1200 mẫu odom, 1199 mẫu TF odom, không có gap >2 s. Đây chưa phải AMCL localization trên map vì R5 đang ngoài khu vực bản đồ; cầu không chuyển lệnh điều khiển. Xem `F0_2_R5_STATIC_STATUS_20261121.md`. Không áp dụng cầu này cho R1–R4.

R1–R4 đã PASS goal ngắn có giám sát trên cùng `map_r1`, nhưng **chưa** xác nhận phiên di chuyển tự động DPGR. R5 đã nhận initial pose trên `map_r1`, nhưng odom/TF mất liên tục khi chỉ chạy localization; chưa bật Nav2/gửi goal, nên giữ trạng thái chưa PASS. Không chuyển cờ `nav2_action`/`pose_topic` trong `config/robots.yaml` thành xác nhận toàn mạng trước khi R5 đạt cổng dữ liệu và arena được duyệt. Chi tiết ở `T3_1_MAP_R1_PROGRESS_20261127.md`.
