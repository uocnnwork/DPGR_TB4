# F1 trên năm TurtleBot 4 — 2026-11-19

## Kết quả đã xác minh

| Mục | Kết quả | Bằng chứng |
| --- | --- | --- |
| F1.1 | `colcon build`, preflight và ROS 2 agent chạy trên R1–R5 trong cùng run; mỗi robot có manifest, heartbeat và dừng khi hết thời lượng | `evidence/f1_infra_all5_20261119/`, `evidence/f1_collected_20261119/f1-infra-20261119c/` |
| F1.3 | R1–R5 mỗi robot sinh một job ảnh camera thật; capture sau trigger, JPEG 4.565–9.741 byte, hash của file spool khớp metadata; không có job thứ hai khi job đang HOLD | `evidence/f1_job_20261119/`, `evidence/f1_collected_20261119/f1-job-20261119a/`; thử frame thay đổi bằng `tests/test_f1_core.py` |
| F1.6 | Trên R1, `preflight → start → status → stop` trả thành công. Thu log của hai run từ đủ năm robot, đối chiếu hash nguồn/đích và audit JSON/sequence đều đạt | `evidence/f1_ops_20261119.json`, hai `collection-audit.json` và `basic-audit.json` trong `evidence/f1_collected_20261119/` |
| Kiểm thử mã | 17/17 test đạt. Test F0 được cập nhật vì camera R1/R4 nay đã xác minh, trong khi pose/map vẫn chưa có | `python3 -m unittest discover -s tests -q` |

Run hạ tầng là `f1-infra-20261119c` (12 giây); run job là `f1-job-20261119a` (30 giây). Cả hai đều tắt WFD radio, transport, mobility và không sửa cấu hình ngoài `~/DPGR_TB4/` trên robot. Trong run job, quyết định là `HOLD/transport_unavailable` đúng kỳ vọng, **không phải chuyển cụm hay truyền ảnh thành công**. File ảnh ở spool trên mỗi robot; lệnh `collect` chỉ thu log, không thu JPEG.

Trên R4–R5, bản cài ROS 2 có resource index ở `~/DPGR_TB4/install/dpgr_tb4`, nhưng shell `setup.bash` không thêm prefix đó vào `AMENT_PREFIX_PATH`. Trình chạy thử đã bổ sung prefix tường minh; sau sửa cả năm robot chạy được. Lệnh vận hành chính cần nạp cùng prefix khi dùng trên R4–R5. `ops.collect` được sửa để đọc dòng JSON cuối của SSH có PTY khi dùng xác thực mật khẩu; lượt thu sau sửa đạt 5/5.

## Các checkpoint còn mở

- F1.2: logic envelope, epoch, lease, replay và roster đã có unit test; chưa có STATUS và SD bằng đúng agent trên WFD thật.
- F1.4: TCP cùng cụm, relay GO và APP_ACK có unit test loopback; chưa chứng minh socket gắn vào interface WFD và ảnh đi qua nhóm thật. Việc này đi cùng F0.5 restore watchdog và F2.1–F2.2.
- F1.5: log/manifest/hash/heartbeat/job đã được xác minh trên 5 robot. Các trường sự kiện radio, SD, route, pose/Nav2, transaction, ACK ảnh chưa thể phát sinh trong run radio/mobility OFF; cần kiểm khi những nhánh này mở. Chưa ép lỗi ghi đĩa trên robot.
- Gate F1 toàn phần cần pose map/waypoint và đường ảnh WFD; quay lại sau F0.2, F0.5 và F2 smoke. F0.2–F0.5 vẫn để mở; không coi việc F1.1/F1.3/F1.6 đạt là hoàn tất F0.

Lỗi bước đầu `dpgr_ops: command not found` do executable của ament phải gọi qua `ros2 run`; sau đó R4–R5 không tìm package do thiếu `AMENT_PREFIX_PATH`. Các evidence lỗi đầu giữ nguyên ở `evidence/f1_infra_20261119/`, `evidence/f1_infra_retry_20261119/` và `evidence/f1_infra_setup_retry_20261119/`; run đạt là các evidence ghi trong bảng trên.
