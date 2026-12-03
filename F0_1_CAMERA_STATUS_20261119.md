# F0.1-C — kiểm tra camera OAK-D trên năm TurtleBot 4 (2026-11-19)

**Checkpoint F0.1-C: PASS (5/5 robot có frame thật).** Các phép đo chỉ đọc ảnh để lấy metadata và kích thước JPEG; không lưu nội dung ảnh. Các lệnh bật camera dùng dịch vụ ROS sẵn có, không sửa cấu hình hệ thống. R1 bắt đầu phát ảnh lại sau thao tác hiện trường; nguyên nhân chính xác vì sao hai lệnh `start_camera` trước đó hết hạn chưa được khẳng định.

| Robot | Kết quả | Topic ảnh thô / kiểu | QoS publisher | 10 frame khác timestamp | JPEG Q80 mẫu | Ghi chú |
| --- | --- | --- | --- | ---: | ---: | --- |
| R1 | Đạt phép đo frame | `/robot1/oakd/rgb/preview/image_raw` / `sensor_msgs/msg/Image` | RELIABLE, VOLATILE | 10, khoảng 30 fps ngắn hạn | ~16,4 KiB | Sau hai lượt `start_camera` qua CLI hết hạn, phép đo mới đã nhận frame và thấy publisher `oakd`; không kết luận nguyên nhân trước đó chỉ từ timeout. |
| R2 | Đạt phép đo frame | `/robot2/oakd/rgb/preview/image_raw` / `sensor_msgs/msg/Image` | RELIABLE, VOLATILE | 10, khoảng 30 fps ngắn hạn | ~6,4 KiB | Camera đã phát ảnh khi kiểm; frame đầu trễ ~0,64 s rồi giảm dần ~0,41 s trong phép đo, cần đo ổn định trước khi chốt `max_frame_age_s`. |
| R3 | Đạt phép đo frame | `/robot3/oakd/rgb/preview/image_raw` / `sensor_msgs/msg/Image` | RELIABLE, VOLATILE | 10, khoảng 5–6 fps ngắn hạn | ~4,5 KiB | `start_camera` trả `success=True`; tốc độ thấp hơn R2/R4/R5, cần đo lại dài hơn trước run chính. |
| R4 | Đạt phép đo frame | `/robot4/oakd/rgb/preview/image_raw` / `sensor_msgs/msg/Image` | RELIABLE, VOLATILE | 10, khoảng 30 fps ngắn hạn | ~9,6 KiB | `start_camera` trả `success=True`. Đồng hồ robot vẫn ở **2025-07-29**, nên timestamp tuyệt đối chưa dùng để ghép log toàn mạng; cần đồng bộ bền. |
| R5 | Đạt phép đo frame | `/robot5/oakd/rgb/preview/image_raw` / `sensor_msgs/msg/Image` | RELIABLE, VOLATILE | 10, khoảng 30 fps ngắn hạn | ~8,3 KiB | `start_camera` trả `success=True`. |

Kích thước ảnh thô của cả năm robot là **250×250 BGR8 = 187.500 byte/frame**. Kích thước JPEG nêu trên thay đổi theo cảnh, chỉ là mẫu để ước lượng; run thực phải log byte/hash cho từng ảnh. QoS từng robot được kiểm bằng `ros2 topic info -v` sau khi có publisher thật.

Bằng chứng chính: `evidence/f0_1_camera_r1_retry_20261119/`, `evidence/f0_1_camera_probe_r2r3_20261119/`, `evidence/f0_1_camera_r3_rate_v2_20261119/`, `evidence/f0_1_camera_qos_20261119/`, `evidence/f0_1_camera_start_r{1,3,4,5}_20261119.json`, và `evidence/f0_1_camera_r1_diag_v3_20261119.json`. Trên R1–R3, `ros2 topic list` có thể bỏ sót topic khi camera chưa bật; kết quả PASS dựa trên frame đăng ký trực tiếp và QoS publisher sau khi bật, không dựa vào tên topic đơn lẻ.

F0.1-C chỉ xác nhận đường nhận frame hiện tại. Trước run chung vẫn cần (1) đồng bộ bền clock R4 để dùng timestamp xuyên robot; (2) đo frame age/fps dài hơn trên R2 và R3, rồi khóa `max_frame_age_s` hợp lý cho job ảnh; (3) preflight camera lại sau reboot/dock vì trạng thái bật có thể đổi. Các việc này thuộc Gate F0/F1 vận hành, không làm mất bằng chứng camera 5/5 hiện tại. F0.1-C không tự xác nhận WFD, bản đồ hay Nav2.
