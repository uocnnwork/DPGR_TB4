# F1.5a — Log tĩnh trên năm TurtleBot 4 (22-11-2026)

## Phạm vi

Không di chuyển robot, không cần map và không đổi cụm trong lượt này. Audit dùng log gốc đã thu từ `f1-infra-20261119c` (năm robot) và `f23-move-20261122c` (R1/R2/R5, đứng yên). Mã logger mới được build trong project `~/DPGR_TB4` trên R1–R5; phép thử mới chỉ ghi hai bản ghi giả lập trong `~/DPGR_TB4/logs/f1_5_static_probe/` ở từng robot, không chạy job camera hay WFD.

## Thay đổi và phép kiểm

- `EventLog` vẫn ghi một seq chung cho event/metric, UTC ns, monotonic ns và manifest có hash cấu hình/mã. Bổ sung `fsync` tối đa mỗi 5 giây và trước khi xoay file, giữ flush mỗi bản ghi. Khi lỗi ghi xảy ra, logger đặt cờ fail-closed, in cảnh báo lên stderr để còn thấy ngay cả khi volume log lỗi, và từ chối mọi bản ghi/job mới.
- Heartbeat của agent bổ sung CPU user/system; đã có max RSS, load average, dung lượng đĩa, trạng thái nhóm, route và radio link khi có transport. Thông tin radio/RSSI chỉ có khi interface trả về được; không điền giá trị giả.
- `tools/f1_5_static_audit.py` kiểm manifest, identity, seq liên tục giữa event/metric, UTC/monotonic, metadata ảnh phát hành và ACK tại nguồn. `evidence/f1_5_static_20261122/audit.json`: năm robot ở run hạ tầng đạt; R1/R2/R5 ở run MOVE có lần lượt 361/277/278 dòng và đều đạt. Run MOVE có job, SD, STATUS, reservation, detach/join, APP_VERIFY, ảnh và ACK; đây là log một lượt thực đã chạy trước đó, không phải số liệu hiệu năng mới.
- `python3 -m pytest -q`: 42/42 pass. Hai test mới thử lỗi stream giả lập và rotate/sync. Năm robot build thành công; `evidence/f1_5_static_20261122/deploy/` lưu hash mã và kết quả build. Mỗi robot thử logger trong thư mục riêng: seq `[1, 2]`, `failure_reason=injected_write_failure`, bản ghi tiếp theo bị từ chối và stderr có cảnh báo; `evidence/f1_5_static_20261122/live_probe.json` lưu kết quả.

## Phát hiện và giới hạn

Audit nghiêm ngặt phát hiện một dòng `LOCAL_MEMBER_ADMITTED` trong log F1.4 cũ của R2 có `robot_id=R5`; dòng này được tạo bằng phiên bản logger cũ và không được sửa lại. Log F2.3 mới không lặp lỗi định danh. Vì vậy không dùng F1.4 cũ để tuyên bố pass audit danh tính từng dòng; có thể vẫn dùng riêng bằng chứng ảnh/hash theo báo cáo F1.4 với ghi chú nguồn log cũ.

Phần F1.5b còn mở: timeline pose/waypoint/Nav2 khi robot di chuyển, heartbeat CPU/RAM/đĩa của agent đầy đủ khi vừa di chuyển vừa truyền, rotate trong run dài và thu log cả năm robot từ cùng một run. Lỗi logger trong phép thử này là injection, chưa thử đĩa vật lý đầy hoặc mất điện. Không dùng phép thử tĩnh này để tuyên bố đã đo hiệu năng mạng.
