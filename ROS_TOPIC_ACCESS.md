# Cách truy cập topic ROS trên từng TurtleBot 4

Ghi nhận ngày 20/11/2026. **Luôn chạy lệnh trên chính robot qua SSH** trước khi đánh giá một topic không có dữ liệu. Không sửa DDS/domain của robot để “cho giống” robot khác; WFD và ROS DDS là hai lớp khác nhau. Mọi file thử/log mới của DPGR phải nằm trong `/home/ubuntu/DPGR_TB4/`.

| Robot | SSH quản trị | ROS_DOMAIN_ID sau `setup.bash` | RMW sau `setup.bash` | Namespace/topic prefix | Trạng thái sử dụng |
|---|---|---:|---|---|---|
| R1 | `ubuntu@10.11.57.171` | `32` | `rmw_fastrtps_cpp` | `/robot1` | Đang kiểm lỗi: SSH được nhưng hiện chưa nhận scan/odom/battery |
| R2 | `ubuntu@10.11.57.172` | `32` | `rmw_fastrtps_cpp` | `/robot2` | Scan/odom/TF cục bộ nhận mẫu sau `start_motor` |
| R3 | `ubuntu@10.11.57.173` | `32` | `rmw_fastrtps_cpp` | `/robot3` | Scan/odom/TF mới; AMCL và goal Nav2 ngắn 0,35 m đã PASS ngày 20/11 |
| R4 | `ubuntu@10.11.57.174` | `0` | `rmw_cyclonedds_cpp` | `/robot4` | **Tạm không sử dụng theo yêu cầu mới**; không chạy thêm phép thử |
| R5 | `ubuntu@10.11.57.175` | `0` | `rmw_cyclonedds_cpp` | `/robot5` | Sau reboot scan/odom/TF nền mới; odom/TF mất mẫu khi Nav2 active, chưa thử goal |

Lệnh tiếp tục nhanh (mỗi lệnh chạy **trên robot tương ứng**, sau khi `source /etc/turtlebot4/setup.bash`):

| Robot | Lệnh kiểm topic đã dùng và bước kế tiếp |
|---|---|
| R1 | `python3 ~/DPGR_TB4/tools/f0_2_pose_audit.py --robot 1 --duration 10` → hiện chưa có scan/odom; kiểm nguồn Create 3/ROS nền tại chỗ trước khi dùng AMCL. |
| R2 | `python3 ~/DPGR_TB4/tools/f0_2_pose_audit.py --robot 2 --duration 10` → nếu scan mất, thử `f0_2_lidar_motor.py --robot 2 --action start`. Nếu service không tồn tại, kiểm tra tiến trình `rplidar_composition` và journal; xem quy trình khôi phục riêng R2 bên dưới. Sau đó bật localization `/robot2`. |
| R3 | `python3 ~/DPGR_TB4/tools/f0_2_pose_audit.py --robot 3 --duration 10` → nếu scan mất sau reboot, gọi `f0_2_lidar_motor.py --robot 3 --action start`; sau đó bật localization `/robot3`. |
| R4 | **Không chạy lệnh lúc này.** Lưu thông tin domain 0/CycloneDDS để dùng khi được yêu cầu tiếp tục. |
| R5 | `python3 ~/DPGR_TB4/tools/f0_2_pose_audit.py --robot 5 --duration 10` → nếu scan mất, gọi `f0_2_lidar_motor.py --robot 5 --action start`; kiểm lại odom vì có một lượt ngắt quãng. |

## Quy trình chung để đọc topic

Ví dụ R3; thay `3` và IP đúng theo bảng. Mỗi cửa sổ SSH mới phải nạp môi trường của chính robot:

```bash
ssh ubuntu@10.11.57.173
source /etc/turtlebot4/setup.bash
printenv ROS_DOMAIN_ID RMW_IMPLEMENTATION
export ROS2CLI_DISABLE_DAEMON=1
export ROS_LOG_DIR="$HOME/DPGR_TB4/logs/f0"
```

Trên R1–R3, FastDDS từng làm `ros2 topic list`/`ros2 topic info` không hiện endpoint dù đăng ký theo **tên và kiểu tường minh** nhận mẫu. Vì vậy hãy thử đọc thật trước khi kết luận topic mất:

```bash
timeout 10 ros2 topic echo /robot3/scan sensor_msgs/msg/LaserScan --once --field header
timeout 10 ros2 topic echo /robot3/odom nav_msgs/msg/Odometry --once --field header
timeout 10 ros2 topic echo /robot3/battery_state sensor_msgs/msg/BatteryState --once --field percentage
python3 ~/DPGR_TB4/tools/f0_2_pose_audit.py --robot 3 --duration 10
```

Lệnh audit trên đăng ký trực tiếp theo kiểu ROS và xuất một JSON gồm scan, odom, AMCL pose, TF `map→odom` và `odom→base_link` cùng tuổi mẫu. Khi localization chưa bật, `amcl_pose_missing`/`tf_map_odom_missing` là bình thường; scan/odom phải có trước khi thử localization. Topic TF động là `/robot3/tf`, TF tĩnh là `/robot3/tf_static`, không giả định `/tf` chung.

Nếu không có scan nhưng ROS nền còn chạy, thử **chỉ bật mô-tơ LiDAR**, không gửi lệnh bánh xe:

```bash
python3 ~/DPGR_TB4/tools/f0_2_lidar_motor.py --robot 3 --action start
python3 ~/DPGR_TB4/tools/f0_2_pose_audit.py --robot 3 --duration 10
```

Đã áp dụng thành công cho R2, R3 và R5. Trên R1, service `start_motor` đã timeout và đồng thời odom/battery vắng; **không lặp vô hạn**. Kiểm nguồn/ROS base của R1 tại hiện trường rồi thử lại. R4 được ghi để lần sau nhớ môi trường DDS nhưng hiện không tham gia kiểm thử.

**Bài học thử trên R2 ngày 20/11:** lần này `start_motor` không tồn tại vì chính tiến trình `rplidar_composition` đã thoát sau lỗi `Cannot start scan: '80008000'`. Không kết luận phần cứng hỏng chỉ từ việc thiếu `/scan`. Khởi chạy lại *riêng driver LiDAR* bằng cùng tham số của TB4, trong `~/DPGR_TB4/`, đã nhận lại `/robot2/scan` mới cùng odom/TF. Localization tiếp đó kích hoạt map server/AMCL. Initial pose `(0,-0.5,0.82)` với stamp 0 được AMCL nhận, tạo `map→odom`; `request_nomotion_update` giúp phát `amcl_pose` một lần khi đứng yên, nhưng topic này không liên tục mỗi 2 s. `ros2 lifecycle get` trả `Node not found` dù các tiến trình đã khởi chạy; trên FastDDS/domain 32 không dùng riêng kết quả CLI discovery làm bằng chứng vắng node. Xem `F0_2_R2_PILOT_20261120.md` và log gốc. Chỉ áp dụng thao tác khôi phục driver này cho robot khác sau khi xác nhận đúng thiết bị serial, namespace và tham số trên chính robot đó; tránh mở hai driver cùng chiếm `/dev/RPLIDAR`.

Khi đã bật localization và biết tọa độ đầu thực tế, dùng `~/DPGR_TB4/tools/f0_2_set_initial_pose.py --robot N --x X --y Y --yaw YAW` rồi chạy lại audit. Xem [quy trình F0.2](F0_2_LOCALIZATION_RUNBOOK.md) trước mọi goal di chuyển.

## Những gì đã kiểm, để lần sau không lặp nhầm

- Map `map_official.yaml/.pgm` cùng hash trên cả năm robot; có thể nạp map server/AMCL theo `/robotN`. Điều này không chứng minh pose đã hội tụ.
- Ngày 20/11: R2/R3/R5 có scan mới sau khi bật LiDAR; R1 không có scan, odom hoặc battery dù SSH/tiến trình nền còn; R4 đã được thử **trước** khi có yêu cầu tạm dừng, nay không thử thêm.
- R1–R3 dùng FastDDS/domain 32; R5 dùng CycloneDDS/domain 0. Tránh chạy lệnh ROS trên máy chủ mà không khớp cả domain và RMW, vì “không thấy topic” khi đó không phản ánh trạng thái trên robot.
- Bằng chứng chi tiết: `evidence/f0_2_pose_audit_baseline_20261120.json`, `evidence/f0_2_scan_probe_20261120.json`, `evidence/f0_2_lidar_start_20261120.json`, `evidence/f0_2_r1_r5_retry_20261120.json`.
