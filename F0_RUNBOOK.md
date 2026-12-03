# F0 — năm TurtleBot 4

F0.0, F0.1, F0.1-C và **F0.5 cho phiên đứng yên** đã có bằng chứng. Gate F0
cho chạy di chuyển vẫn mở vì map/localization, trần Nav2 và phép dừng goal
khi đang di chuyển thật (F0.2–F0.3); F0.4 còn cần khảo sát vùng phủ với
công suất đã đo. Xem [task.md](task.md) và [F0_5_RESULT_20261122.md](F0_5_RESULT_20261122.md).

## Trước mỗi phiên WFD

1. Xác nhận đúng R1–R5 bằng serial/IP, không có `private-wfd-active.json`,
   phiên DPGR trước đã dừng, người quan sát và E-stop sẵn sàng.
2. Chụp baseline riêng mỗi robot: serial, UUID profile quản trị, IP, boot ID,
   `iw dev wlan0 info` TX power đọc từ driver, các interface P2P có sẵn.
   Không coi lệnh đặt TX power thành công nếu giá trị đọc lại không thay đổi.
3. Hẹn giờ `systemd-run` chạy script restore **trên chính robot** và xác nhận
   timer `active` trước khi nhường/ngắt radio. Script nằm trong
   `~/DPGR_TB4/src/DPGR_TB4/tools/`; log/baseline ở `~/DPGR_TB4/state/`.
4. Chỉ sau bước 1–3 mới bắt đầu agent/nhóm WFD. Dừng bình thường qua
   `dpgr_ops stop` của đúng run; kiểm log `NAV2_CANCEL_ON_STOP` nếu có goal,
   sau đó kiểm restore JSON, UUID/IP, TX power đọc lại và SSH quản trị.
5. Nếu mất SSH, không ra lệnh thay đổi thêm qua mạng. Đợi watchdog tại robot
   chạy, thử lại SSH và đối chiếu baseline. Nếu không khôi phục trong hạn đã
   đặt, người quan sát xử lý tại chỗ.

## Phép thử F0.5 đã thực hiện

Từng robot một: chụp baseline, hẹn timer 20 s, chủ động ngắt `wlan0`, chờ
watchdog, kiểm log restore và SSH. Cả năm đạt. Sau đó reboot tuần tự và
kiểm boot ID mới/profile/IP/TX power; cả năm đạt. R1 có thêm lượt giảm TX
31→24 dBm trước khi watchdog khôi phục về 31 dBm. Hủy goal được thử bằng
action server giả lập trong ROS domain 231 trên R1, không phát lệnh chuyển động.
Điều này chưa thay thế thử dừng Nav2 khi robot đang chạy thật ở F0.3.

Các lệnh tái lập kiểm tra từng robot (chọn run ID mới, không dùng lại ID đã có):

```bash
python3 tools/f0_5_watchdog.py prepare R1 --run-id f05-new-YYYYMMDD --out evidence/f05-new-YYYYMMDD
python3 tools/f0_5_watchdog.py exercise R1 --run-id f05-new-YYYYMMDD --out evidence/f05-new-YYYYMMDD
python3 tools/f0_5_reboot.py R1 --run-id f05-new-YYYYMMDD --out evidence/f05-new-YYYYMMDD
```

Lệnh `exercise` **cố ý làm mất Wi-Fi quản trị**; chỉ chạy khi robot rảnh,
có người quan sát và watchdog đã được bộ công cụ xác nhận. Để thử TX thật,
thêm `--tx-test-dbm 24` vào `exercise`; mức này phải thấp hơn baseline đo được.

## Việc còn lại để đóng toàn Gate F0

- Hoàn tất map/TF/localization trong cùng frame, thử Nav2 goal ngắn cho từng
  robot và kiểm dừng goal/giới hạn vận tốc khi di chuyển thật.
- Khảo sát F0.4: mức TX đọc lại, băng thông/khoảng cách và khả năng kết nối
  quản trị/WFD tại khu vực dự kiến. R1 đã chứng minh driver cho phép 24 dBm
  và restore, nhưng chưa suy rộng vùng phủ ra cả năm robot.
