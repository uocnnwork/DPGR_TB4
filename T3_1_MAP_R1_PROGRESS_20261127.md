# T3.1 — kiểm định `map_r1` trên năm TurtleBot 4 (27/11/2026)

## Phạm vi và map

Đây là phép xác nhận chức năng định vị/goal ngắn có người giám sát, **chưa** phải run mạng DPGR có di chuyển ngẫu nhiên. Robot chỉ được ghi/đọc file trong `~/DPGR_TB4/`; không đổi ROS hệ thống. Người vận hành cung cấp vị trí và hướng **ước lượng**, đang theo dõi và có thể dừng khẩn cấp. Vị trí thật được AMCL/TF ước lượng lại trước khi gửi goal.

`maps/map_r1.yaml`: SHA-256 `7feb2c39a0d775482a93164f15cd426a6e9f6e138bb7c36e4010995a10698e06`. `maps/map_r1.pgm`: SHA-256 `6826a0f78a539a3323ad3099d77601efdaff4ba8f09951ef05745ed86250fa8d`. Cả hai file đã được đối chiếu cùng hash trên R1–R5. Map 374 × 561 ô, 0,05 m/ô, origin (−10,1; −14,6) m. Bản `map_official` cũ được giữ riêng. **Cập nhật 27/11:** `map_r1` được chọn làm map chính; `config/arena.yaml` dùng đa giác [(-3,5;−1), (0,25;0), (−5,25;12), (−9;10,5)] theo thứ tự và loại waypoint gần biên hoặc ô occupied/unknown trong map. Diện tích hình học của đa giác xấp xỉ 50,94 m²; diện tích đi được nhỏ hơn do biên an toàn và vật cản. Map gốc không bị sửa.

[Ảnh đối chiếu đa giác trên bản đồ](evidence/map_r1_arena_20261127.png). Cấu hình và mã kiểm tra đã được đồng bộ vào `~/DPGR_TB4/src/DPGR_TB4` trên cả năm robot, gói ROS được xây dựng lại; mỗi bản mã đã cài đọc được đúng hash map và phân biệt một điểm trong/ngoài vùng. Bước đồng bộ này chỉ kiểm phần mềm đứng yên; phép đối chiếu R2 tiếp theo được ghi bên dưới.

**Đối chiếu bổ sung với R2 trong ngày 27/11:** người vận hành xác nhận bốn cạnh đa giác đúng vùng sàn; R2 hoàn thành một goal ngắn có quan sát, không va chạm/vượt biên. Bốn đường Nav2 dự kiến tới điểm gần từng cạnh đều hợp lệ theo polygon và occupancy map, nhưng robot không đi hết bốn đường. Xem `T3_1_R2_ARENA_VALIDATION_20261127.md`. Chưa coi đây là PASS toàn bộ T3.1 vì R3/R5 và footprint/vật cản mới còn mở.

## Kết quả theo robot

| Robot | Pose đầu vào do người vận hành ước lượng | Pose TF trước goal (m; rad) | Covariance xy trước goal (m²) | Goal gửi (m) | Kết quả | Pose TF sau goal (m; rad) |
|---|---|---|---:|---|---|---|
| R1 | (0; 0), hướng (−7; 12) | (0,150; 0,070; 2,098) | 0,320 | (−0,150; 0,070) | SUCCESS, 36,16 s | (−0,143; 0,083; 2,034) |
| R2 | (−1,5; 0), cùng hướng | (−1,389; 0,033; 2,030) | 0,379 | (−1,523; 0,302) | SUCCESS, 9,19 s | (−1,495; 0,242; 2,020) |
| R3 | (−2; 2), cùng hướng; pin 27% | (−1,533; 2,278; 2,016) | **0,524** | (−1,640; 2,510) | SUCCESS, 7,71 s | (−1,615; 2,445; 2,008) |
| R4 | (−3; 0), cùng hướng | (−3,031; −0,048; 1,959) | 0,347 | (−3,144; 0,230) | SUCCESS, 7,76 s | (−3,120; 0,170; 1,951) |
| R5 | (−1; −0,25), cùng hướng | (−0,805; −0,187; 2,029), **TF sau đó cũ** | 0,367 | Không gửi | CHẶN bởi mất odom/TF | Không có |

R1–R4 có scan, odom, `map→odom` và `odom→base_link` mới sau goal. R3 ở gần (−2; 2) có khoảng trống tính từ bản đồ >0,6 m trên đoạn goal ngắn; đo 20 s khi Nav2 active có 156 scan, 380 odom, 156 `map→odom`, 383 `odom→base_link`, không có gap >1 s. Goal R3 đạt sau khi khởi động lại robot và nạp `/etc/turtlebot4/setup.bash`; `ros2 topic list` một mình trên FastDDS có thể không hiện topic dù subscriber kiểu tường minh nhận được dữ liệu. R3 vẫn cần đo lại covariance vì 0,524 m² vượt ngưỡng thử nghiệm 0,5 m² trong `config/arena.yaml`; không bật waypoint tự động từ kết quả này.

R4 lúc đầu được ước lượng gần (1,5; −4), pose TF nằm cách ô chiếm chỗ chỉ khoảng 0,25 m nên **không gửi goal ở đó**. Người vận hành đặt lại R4 gần (−3; 0); từ pose TF mới, vùng trống trên bản đồ >1 m. Cấu hình Nav2 R4 được tách riêng, không dùng lẫn R5. Trước goal, audit 15 s xác nhận bốn luồng scan/odom/TF liên tục, gap lớn nhất <0,2 s.

## Chẩn đoán R5 và cổng còn mở

**Kiểm lại 27/11 ở vị trí mới do người vận hành ước lượng:** R3 gần (−3,5; 4), hướng về (−7; 12), được cấp initial pose riêng. Sau khi localization và Nav2 hoạt động, scan/odom/hai cạnh TF liên tục 30 s (gap lớn nhất <0,39 s), covariance trước goal 0,061 m². Người vận hành quan sát và cho phép thử; đường 0,319 m qua 11 điểm được planner kiểm hợp lệ. Goal Nav2 đến (−3,694; 4,223) trả SUCCESS sau 9,12 s, pose sau (−3,661; 4,161), covariance 0,072 m². **R3 đã đạt cổng riêng**; giá trị 0,524 m² trong bảng phía trên là mẫu cũ, không còn là điểm chặn.

R5 gần (−2,75; 4), cùng hướng, đã nhận initial pose riêng: AMCL có covariance khoảng 0,075 m². Khi chỉ có localization, một lượt đo ngay lúc khởi tạo có odom/TF gián đoạn 9–10 s. Sau khi duy trì subscriber luồng Create 3 raw 25 s để khám phá topic ổn định, lượt đo 60 s khi chỉ có localization nhận 1126 odom, 476 `map→odom`, 1139 `odom→base_link`, không gap >1 s; luồng raw/republished trong 100 s cũng không gap >2 s. Tuy nhiên khi bật Nav2 cấu hình tải nhẹ, 60 s tiếp theo chỉ nhận 240 odom, 144 `map→odom`, 252 `odom→base_link`, với gap lớn nhất lần lượt 19,36/18,97/18,89 s. Luồng raw Create 3 cũng mất liên tục 22,11 s trong 120 s; scan vẫn đều. Nav2 lặp thông báo loại scan vì timestamp sớm hơn TF cache. Vì vậy **R5 chưa an toàn để gửi goal**, dù người vận hành sẵn sàng quan sát; T3.1 toàn mạng vẫn mở. Bằng chứng trên R5: `~/DPGR_TB4/logs/t31_recheck_r5_20261127/{warmup_upstream.json,nav2_upstream.json,nav2.log}`. Các tiến trình Nav2 thử nghiệm cũ chỉ thuộc DPGR đã được dọn trước lượt đo; kết quả cho thấy chỉ khởi tạo subscriber không giải quyết được gián đoạn khi Nav2 có tải.

Thử tiếp cùng ngày với Nav2 ở mức ưu tiên thấp, giới hạn trên hai CPU và tắt log INFO scan-filter cũng **không** đạt: audit 60 s có gap odom 22,56 s, `map→odom` 26,02 s, `odom→base_link` 22,06 s; cuối cửa sổ odom/TF đã cũ hơn 12 s. Scan vẫn liên tục. Luồng raw odom/TF mất hoàn toàn trước cuối phép đo 110 s. Bằng chứng: `~/DPGR_TB4/logs/t31_recheck_r5_20261127/{priority_upstream.json,nav2_priority.log}`. Không gửi goal; mọi launch chẩn đoán đã được dừng. Điều này loại trừ việc chỉ giảm log/độ ưu tiên Nav2 là đủ khắc phục.

Sau reboot R5, phép kiểm rất sớm có LiDAR nhưng chưa có odometry vì đế Create 3 chưa khởi động xong. Người vận hành sau đó xác nhận các đèn đã sáng; đo lại **không chạy localization** trong 15 s có 231 raw odom, 238 raw odom TF, 282 odom/TF phát lại và 120 scan, không có gap >2 s. Do đó không dùng phép đo quá sớm để kết luận robot hỏng.

Khi chỉ mở `turtlebot4_navigation localization.launch.py` trên `map_r1` và cấp initial pose, TF có lúc mới nhưng cuối cửa sổ 6 s tuổi odom/TF ≈4,4 s. Kiểm upstream 20 s khi localization hoạt động: **0 raw odom, 0 raw odom TF**; odom/TF phát lại có 160 mẫu đầu rồi ngừng **10,74 s** trước khi cửa sổ kết thúc; scan vẫn 159 mẫu. Đã dừng localization, không khởi động Nav2 và không gửi goal. Sau dừng, raw odom/TF xuất hiện lại ở cuối cửa sổ kiểm 15 s. Hiện chỉ chứng minh tương quan giữa tải/đường ROS của localization và gián đoạn dữ liệu; chưa xác định dứt khoát nguyên nhân là Create 3, Zenoh, DDS hay tải CPU.

**Còn phải làm trước Gate 3:** tìm và sửa gián đoạn odom/TF R5 khi localization và Nav2 active; đo tối thiểu 30–60 s liên tục với pose/scan mới rồi mới thử goal ngắn có giám sát; đo lại covariance R3 dưới ngưỡng; đối chiếu đa giác đã chốt và footprint với sàn thật, kiểm đường Nav2 không vượt biên. Pose cuối của R1 (−0,143;0,083) và R5 (−0,805;−0,187) ở quá gần mép theo biên an toàn cấu hình, nên không tự cấp waypoint cho hai vị trí ấy. Đồng bộ config/code mới lên robot trước run. **T3.1 tổng thể chưa PASS**. Tuyệt đối không dùng pose cũ của R5 để quyết định MOVE/relay hoặc chạy waypoint.

Thử bổ sung trên R5 với cầu cảm biến **chỉ đọc** từ domain 0 sang domain 35 (không chuyển lệnh vận tốc): khi chỉ có localization trên domain 35, TF tại pose khoảng (−0,829; −0,219; 2,014 rad) mới, rồi audit 30,023 s nhận 600 odom, 600 `odom→base_link`, 239 `map→odom`, 240 scan, không gap >1 s. Điều này chứng minh nhánh định vị đứng yên có thể ổn định khi tách domain. Tuy nhiên, khi bật thêm Nav2 cấu hình tải nhẹ trong domain 35, audit 35,082 s chỉ nhận 246 odom và 142 `map→odom`; gap dài nhất lần lượt 6,628 s và 10,406 s, mẫu cuối cũ hơn 7 s. **Vẫn không gửi goal**: cầu hiện tại không chuyển lệnh điều khiển và dữ liệu không đạt cổng an toàn. Các launch/bridge chẩn đoán được dừng sau phép đo. Cần tìm nguyên nhân tải/đường ROS khi Nav2 hoạt động hoặc chọn cấu trúc định vị/điều hướng khác đã kiểm soát tải; không đánh dấu PASS chỉ dựa vào 30 s localization đứng yên.

## Tái lập và nhật ký

R1–R3 dùng `/etc/turtlebot4/setup.bash` (FastDDS, domain 32) và `launch/nav2_f0_2_tb4.launch.py` với YAML riêng từng robot. R4/R5 dùng CycloneDDS, domain 0; R4 dùng `launch/nav2_f0_2_tb4_r4.launch.py` và YAML R4. Map, cấu hình, công cụ và log nằm trong `~/DPGR_TB4/`; log từng robot ở `logs/t31_r1/` đến `logs/t31_r5/` (`localization.log`, `nav2.log` nếu có). Công cụ xác nhận: `tools/f0_2_set_initial_pose.py`, `f0_2_amcl_nomotion.py`, `f0_2_amcl_covariance_audit.py`, `f0_2_tf_pose_audit.py`, `f0_2_stream_gap_audit.py`, `f0_2_short_goal.py`; R5 thêm `f0_2_r5_upstream_audit.py`. Các tiến trình launch thử đã được dừng sau lượt; cần kiểm lại không còn child Nav2 trước run tiếp theo.
