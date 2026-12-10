# Chuẩn bị pi5-white cho phép kiểm ROS 2/DDS, 29/11/2026

## Phạm vi

Người vận hành chưa thể dùng robot. Phép kiểm này dùng pi5-white (`pi5@100.108.7.78`) để chuẩn bị **bản DPGR hiện tại** và kiểm tra riêng bộ phát/nhận odometry trên ROS 2 Jazzy. Pi 5 không có đế Create 3, nên không thể dùng kết quả này để đóng T3.1 của R5 hoặc kết luận nguyên nhân ngắt odometry trên robot.

## Đồng bộ và xây dựng

- Bản mã hiện tại được đưa vào `~/DPGR_TB4/src/DPGR_TB4` trên Pi 5. Bản cũ ở `~/DPGR_TB4/` và log cũ được giữ nguyên. Gói triển khai được đối chiếu SHA-256 `1065ce7193819b642f088d57c6dd04494256d89a41259a19bd32c68547a60643`.
- Gói ROS `dpgr_tb4` được xây dựng thành công với `colcon` tại `~/DPGR_TB4/build/pi5_current` và `~/DPGR_TB4/install/pi5_current`; `ros2 pkg prefix dpgr_tb4` trỏ tới bản cài mới.
- 70/70 kiểm thử của bản mã mới đạt trên Pi 5. Bộ triển khai đã bổ sung duy nhất fixture `evidence/f2_3_20261122/f23-move-20261122c` mà sáu kiểm thử audit cần, không chép toàn bộ log/ảnh cũ lên Pi 5.

## Phép thử DDS độc lập

Trên Pi 5 đã cài `ros-jazzy-rmw-fastrtps-cpp` và `ros-jazzy-rmw-cyclonedds-cpp`. Công cụ `tools/dds_odom_probe.py` phát bản tin `nav_msgs/msg/Odometry` giả ở 20 Hz, chỉ trên topic `/dpgr/dds_probe/*`, domain 211. Công cụ không phát lệnh điều khiển hay nối đến robot. Mỗi trường hợp phát khoảng 15 s, bộ nhận chạy 18 s.

| Bộ phát → bộ nhận | Đã phát | Đã nhận | Gap nội bộ lớn nhất | Bỏ số thứ tự |
|---|---:|---:|---:|---:|
| FastDDS → FastDDS | 298 | 298 | 0,050 s | 0 |
| CycloneDDS → CycloneDDS | 299 | 299 | 0,050 s | 0 |
| FastDDS → CycloneDDS | 298 | 298 | 0,051 s | 0 |
| CycloneDDS → FastDDS | 299 | 299 | 0,050 s | 0 |

Log JSON: `~/DPGR_TB4/logs/pi5_dds_probe_20261129/result.json` trên Pi 5. Đây là thử nghiệm **cùng một máy**, không có USB Create 3, `create3_republisher`, Zenoh, Nav2 hoặc tải camera. Kết quả chứng minh Python subscriber/FastDDS và hai RMW có thể trao đổi odometry giả trên Pi 5; nó **không** chứng minh cặp CycloneDDS trên Pi R5 và firmware `I.0.0.FastDDS` trên Create 3 sẽ ổn định. Việc thử FastDDS subscriber trên chính R5 trước đó bị segmentation fault, trong khi Pi 5 không bị, nên lỗi không phải tính chất chung của mã probe.

## Trạng thái và bước tiếp theo

Pi 5 sẵn sàng làm máy chuẩn bị/đối chứng phần mềm. T3.1 R5 vẫn mở. Khi có robot, cần kiểm phiên bản firmware/RMW của Create 3 và Pi R5, chẩn đoán lỗi FastDDS subscriber trên R5, rồi đo raw odom/TF và odom/TF phát lại **trong cùng cửa sổ** ít nhất 60 s ở ba trạng thái: nền, localization, Nav2. Chỉ thử goal nếu mọi luồng và pose đều đạt cổng trong `task.md`. Không thay đổi cấu hình ROS hệ thống hoặc firmware trên robot trong phép thử Pi 5 này.

Để vào bản cài mới trên Pi 5 khi đang ở đúng mạng Tailscale:

```bash
ssh pi5@100.108.7.78
source /opt/ros/jazzy/setup.bash
source ~/DPGR_TB4/install/pi5_current/setup.bash
ros2 pkg prefix dpgr_tb4
```
