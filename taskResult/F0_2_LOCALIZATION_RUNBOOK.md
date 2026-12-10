# F0.2 — từ map chung tới kiểm localization và chạy goal đầu tiên

**Cập nhật 27/11/2026:** map chính hiện là `maps/map_r1.yaml`, giới hạn di chuyển nằm trong `config/arena.yaml`; xem `T3_1_MAP_R1_PROGRESS_20261127.md` và `task.md` để biết cổng còn mở. Các số liệu thí điểm R2 và trạng thái robot ngày 20/11 bên dưới là lịch sử, không thay cho kiểm trước lượt chạy mới. Không bật waypoint tự động nếu pose hiện tại ngoài vùng an toàn hoặc chưa kiểm đường Nav2 và sàn thật.

**Quy ước đặt robot từ nay:** người vận hành đặt robot nhìn về mốc phía trên map gần `(−7; 12)`. Với vị trí ước lượng `(x; y)`, dùng `yaw = atan2(12 − y, −7 − x)` làm góc *khởi tạo gần đúng*; vẫn phải đối chiếu LiDAR/AMCL/TF trước khi gửi goal. Không điền cùng một yaw cố định cho robot ở các vị trí khác nhau.

Trạng thái 20/11/2026: map chung đã có trên R1–R5, cùng hash; `localization.launch.py` đã khởi chạy thử khi đứng yên trên cả năm. R2 và R3 đều đã nhận initial pose gần đúng, có scan/odom/TF mới và hoàn thành một goal Nav2 0,35 m có giám sát: R2 dịch 0,2814 m, R3 dịch 0,2882 m theo TF map. [R5 sau reboot](F0_2_R5_PILOT_20261120.md) có scan/odom nền và AMCL, nhưng goal bị chặn vì odom/TF mất mẫu khi Nav2 active; R5 chưa PASS. Xem [thử R2](F0_2_R2_PILOT_20261120.md), [thử R3](F0_2_R3_PILOT_20261120.md) và [profile từng robot](F0_2_ROBOT_PROFILES.md). Chưa xác nhận độ chính xác tọa độ tuyệt đối hoặc duyệt arena toàn phòng. **Tạm không sử dụng R4**; các bước tiếp theo chỉ cho R1/R2/R3/R5 cho đến khi được yêu cầu khác. Không bật `features.mobility` hoặc `safety.motion_verified` cho chạy tự động ở thời điểm này. Xem [bảng truy cập topic theo robot](ROS_TOPIC_ACCESS.md) trước mỗi lần thử.

## Chuẩn bị không làm robot di chuyển

1. Mở [map có trục tọa độ](evidence/f0_2_r2_map_20261120/map_coordinates.png) và [vùng ứng viên](evidence/f0_2_r2_map_20261120/arena_candidate_preview.png). Đường đỏ là hình chữ nhật 27,22 m² sinh từ ô free, lùi 0,60 m khỏi ô unknown/occupied; **chưa phải vùng chạy được duyệt**. Tại phòng, đối chiếu tường, vật cản, mép sàn và các khu vực cấm; xác định footprint thực của TB4. Chỉ sau đó mới chép polygon thích hợp từ `evidence/f0_2_r2_map_20261120/arena_candidate.json` vào `config/arena.yaml`, điều chỉnh nếu cần và điền `robot_radius_m`, `safety_margin_m`, `forbidden_polygons_m`.
2. Ước lượng vị trí/hướng ban đầu của từng robot R1–R5 trên map dưới dạng `[x, y, yaw]`, yaw tính bằng radian; không gán cùng một pose cho tất cả. Pose ban đầu **không cần chính xác tuyệt đối**, nhưng phải đủ gần để AMCL khớp LiDAR với map; kiểm bằng scan, covariance và TF trước goal. Map có thể dùng chung dù robot đặt ở đâu trong khu vực đã quét. LiDAR không tự biết tọa độ toàn cục khi robot vừa khởi động.
3. Trước mỗi lượt, trên robot cần thử: `timedatectl show -p NTPSynchronized; date -u -Is`. **R4 từng lùi về năm 2025 sau reboot**; nếu đồng hồ sai, dừng tại đây và đồng bộ giờ trước. Bốn robot kia báo NTP đồng bộ trong lượt 20/11/2026. Kiểm `sha256sum ~/DPGR_TB4/maps/map_r1.*` khớp `T3_1_MAP_R1_PROGRESS_20261127.md`.
4. Kiểm lại cảm biến bằng lệnh đọc. Trên R2, ví dụ: `source /etc/turtlebot4/setup.bash; python3 ~/DPGR_TB4/tools/f0_2_pose_audit.py --robot 2 --duration 10`. Nếu thiếu scan, dùng `python3 ~/DPGR_TB4/tools/f0_2_lidar_motor.py --robot 2 --action start` rồi audit lại. Nếu service không tồn tại, kiểm tiến trình LiDAR và dùng quy trình khôi phục trong `F0_2_R2_PILOT_20261120.md` sau khi bảo đảm không có driver nào chiếm `/dev/RPLIDAR`. Việc này không làm đế robot di chuyển. Khi chưa bật localization, báo thiếu pose/TF là **đúng dự kiến**. Trên R1/R3, dùng audit đăng ký trực tiếp này thay cho kết luận chỉ dựa vào `ros2 topic list`, vì FastDDS CLI từng bỏ sót endpoint. Ngày 20/11, R2/R3/R5 có scan và odom mới; R1 chưa có cả scan/odom/battery, cần sửa nền ROS/nguồn Create 3 trước khi thử localization.

Mọi lệnh sau đây dùng **một robot tại một thời điểm**. Ví dụ R2 ở `10.11.57.172` với namespace `/robot2`. Thay đồng bộ số `2` và IP cho R1=.171, R3=.173, R5=.175. **Chưa dùng R4.** Mọi file log do ta tạo nằm dưới `~/DPGR_TB4/logs/`.

## Bật localization khi robot đứng yên

SSH vào robot cần thử, mở terminal A và giữ tiến trình này chạy:

```bash
ssh ubuntu@10.11.57.172
source /etc/turtlebot4/setup.bash
mkdir -p ~/DPGR_TB4/logs/f0/localization_live
export ROS_LOG_DIR="$HOME/DPGR_TB4/logs/f0/localization_live"
ros2 launch turtlebot4_navigation localization.launch.py \
  namespace:=robot2 map:="$HOME/DPGR_TB4/maps/map_r1.yaml" use_sim_time:=false
```

Mở terminal B vào **cùng robot**, nạp cùng `setup.bash`. Sau khi AMCL và map server active, lấy `[x,y,yaw]` đã xác định tại hiện trường, thay ba số trong lệnh dưới. Lệnh chỉ gửi initial pose, **không ra lệnh di chuyển**:

```bash
source /etc/turtlebot4/setup.bash
python3 ~/DPGR_TB4/tools/f0_2_set_initial_pose.py \
  --robot 2 --x X_UOC_LUONG --y Y_UOC_LUONG --yaw YAW_RAD
python3 ~/DPGR_TB4/tools/f0_2_pose_audit.py --robot 2 --duration 10
```

Hai mốc R2 `(0,-0.5,0.82)` và `(0.5,3.0,0.733)` là **ước lượng cho hai lần đặt robot trước**, không phải tọa độ chính xác. Sau goal thử, TF map cuối khoảng `(0.669,3.214,0.755)`; nếu robot bị nhấc hoặc xoay, phải ước lượng lại initial pose. Nếu đứng yên mà thiếu mẫu `amcl_pose`, thử `python3 ~/DPGR_TB4/tools/f0_2_amcl_nomotion.py --robot 2` (không di chuyển robot). AMCL không phát liên tục mỗi 2 s khi đứng yên; đọc pose map hiện thời và độ ổn định với `python3 ~/DPGR_TB4/tools/f0_2_tf_pose_audit.py --robot 2 --duration 10`. Kiểm scan/odom/TF mới, drift và covariance trước mỗi goal; TF đứng yên ổn định không chứng minh độ chính xác tuyệt đối.

Yêu cầu audit thấy `scan`, `odom`, `amcl_pose`, `tf_map_odom`, `tf_odom_base_link`; pose phải trong frame `map`, đúng gần vị trí thực, timestamp mới và covariance đạt ngưỡng. Audit in `ready_for_pose_review=true` chỉ là **đủ dữ liệu để người vận hành xem**, chưa tự cấp phép di chuyển. Khi robot đứng yên lâu, AMCL có thể giảm tần suất cập nhật; nếu audit báo pose cũ, không tự bỏ qua cổng. Quan sát lidar/định vị, chỉnh lại initial pose hoặc kiểm TF/thời gian trước khi thử goal.

Ghi pose xác nhận vào `config/arena.yaml` trên máy chủ, sau đó đồng bộ bản cấu hình đã duyệt tới `~/DPGR_TB4/config/` trên cả năm; không ghi pose đoán. Chạy `python3 tools/f0.py validate-config` trên máy chủ. `ready=false` là trạng thái an toàn nếu còn thiếu image/revision, arena hoặc pose.

## Goal ngắn có giám sát — chỉ sau khi các điều kiện trên đạt

Cho robot **rời dock**, đặt trong vùng sàn trống, có người quan sát và sẵn sàng dừng khẩn cấp. Xác nhận vùng chạy tại hiện trường. Chọn **file cấu hình có hậu tố đúng robot** theo [bảng profile F0.2](F0_2_ROBOT_PROFILES.md), không dùng một file chung cho cả mạng: R2/R3 đã PASS goal, R5 chỉ PASS Nav2 bringup và còn bị chặn bởi gap odom/TF; R1/R4 chưa khóa profile. Bản thử dùng MPPI 10 Hz, 400 mẫu, `model_dt=0,1`, vận tốc tuyến tính tối đa 0,05 m/s, góc tối đa 0,2 rad/s và hai file launch cục bộ trong `~/DPGR_TB4/launch/` (`bond_timeout=20 s`, bỏ `nav2_route` chưa cài). **Không dùng bản launch/params cũ `nav2_f0_3_slow.yaml` để suy ra R2 đã PASS.** Đồng bộ đúng profile và công cụ F0.2 từ máy chủ sang thư mục DPGR của robot đích trước khi chạy. Mở terminal C trên robot:

```bash
source /etc/turtlebot4/setup.bash
export ROS_LOG_DIR="$HOME/DPGR_TB4/logs/f0/localization_live"
ros2 launch "$HOME/DPGR_TB4/launch/nav2_f0_2_tb4.launch.py" \
  namespace:=robot2 \
  params_file:="$HOME/DPGR_TB4/config/nav2_f0_2_short_goal_r2.yaml" use_sim_time:=false
```

Kiểm `ros2 lifecycle get /robot2/planner_server`, `/robot2/controller_server`, `/robot2/bt_navigator` đều `active`. Với R2 FastDDS/domain 32, CLI discovery từng trả `Node not found` dù tiến trình chạy: nếu gặp kết quả này, đối chiếu log lifecycle và phép audit topic trực tiếp trước khi kết luận node vắng. Action `/robot2/navigate_to_pose` xuất hiện **không đủ** để chứng minh planner đã sẵn sàng: trên R2, lúc chưa đặt initial pose, action đã có server nhưng `bt_navigator` vẫn inactive do thiếu TF `map→odom`.

Chọn một đích **cách pose TF map hiện tại khoảng 0,3–0,35 m**, hoàn toàn trong đoạn sàn trống đã kiểm trực tiếp và có khoảng hở so với tường/ô unknown lớn hơn footprint cộng biên an toàn. Lấy pose hiện tại từ `f0_2_tf_pose_audit.py`; có thể tính đích tiến thẳng bằng `x_g=x+0,3 cos(yaw)`, `y_g=y+0,3 sin(yaw)`, giữ yaw. Đối chiếu đích đó với map và sàn thật trước khi gửi. Chạy ở terminal D bằng client có giới hạn thời gian và yêu cầu hủy goal khi quá hạn:

```bash
source /etc/turtlebot4/setup.bash
python3 ~/DPGR_TB4/tools/f0_2_short_goal.py \
  --robot 2 --x X_GOAL --y Y_GOAL --yaw YAW_RAD --max-duration 60
```

Không chạy lệnh goal với ký hiệu giữ chỗ chưa thay. Theo dõi vận tốc, odom, pose map và khoảng cách LiDAR; dùng nút dừng khẩn cấp nếu có nguy cơ. Sau goal, audit lại pose/TF; `outcome=succeeded` **và** pose thực dịch theo hướng goal, cảm biến/TF vẫn mới, không có va chạm/hazard mới là PASS cho robot đó. `outcome=failed`, `timeout_cancel_requested`, goal bị từ chối, hoặc robot không dịch là FAIL/chưa xác minh, dù action server có mặt. Lưu log terminal A/C và JSON trước/sau. R2 đã đạt goal 0,35 m sau 9,48 s, dịch khoảng 0,281 m; đây là tham chiếu, không phải ngưỡng thời gian bắt buộc cho robot khác. Chỉ khi goal ngắn đạt và vận tốc thực nằm trong giới hạn mới thử lặp trên R1/R3/R5; R4 tạm hoãn. Một lượt đứng yên hoặc action server có mặt không đóng F0.2/F0.3.

## Kết thúc và đưa vào DPGR

`Ctrl-C` terminal C rồi A khi không còn goal; kiểm không còn tiến trình Nav2 thử và robot đứng yên. Chốt map hash, arena, initial pose, file Nav2, ngưỡng pose, phần mềm và trạng thái đồng hồ trong manifest. Sau khi năm robot có pose và goal thành công mới cập nhật `config/robots.yaml` với `nav2_action=/robotN/navigate_to_pose`, `pose_topic=/robotN/amcl_pose`, `pose_frame=map`; sau đó mới xét bật mobility theo Gate F0. F0.2 hiện **chưa đạt**.
