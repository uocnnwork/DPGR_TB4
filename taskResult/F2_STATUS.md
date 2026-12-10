# F2 — trạng thái SD, ảnh và MOVE trên TurtleBot 4

Ngày cập nhật: 2026-11-22. **F2.2 và F2.3 đã có bằng chứng PASS trên TurtleBot 4** với R2–R5–R1: ảnh nội cụm, hai GO trao SD, HOLD khi B từ chối, MOVE thật sang B với APP_VERIFY trước ảnh/APP_ACK, và rollback về A khi join B bị chặn có kiểm soát. Xem [F2_2_RESULT_20261121.md](F2_2_RESULT_20261121.md) và [F2_3_RESULT_20261122.md](F2_3_RESULT_20261122.md). Phần dưới ghi lại thiết kế phép kiểm ban đầu; không thay thế log gốc. F2.1b về độ tin cậy SD và lựa chọn tham số vẫn còn mở.
Ngày bổ sung: 2026-11-17. Pilot ba Pi của project mô phỏng cho một cặp PASS một-SD/chuyển sớm 84,190 s so với ba-SD/khe cũ 111,462 s, nhưng hai lượt một-SD trước FAIL join. Bản robot hiện đã nối `EarlyIdleMoveGuard` với `RadioOwner`/`ImageTransport` và xác minh trên ba TurtleBot 4. Xem `DPGR/calibration/three_pi/C3_MINIMAL_IDLE_RESULT.md` và báo cáo F2.3 ở trên.
Hiện có 3 Pi rời: 1 Pi 4B (`P1`) và 2 Pi 5 (`P2`, `P3`), không có hai
TB4/Pi 4B để đo đúng cấu hình F2.1. Ba Pi chưa cài ROS 2. Không đổi radio
từ project này khi chưa có watchdog/restore F0 được thử tại chỗ; một lượt Pi 5
trước đã khôi phục đường quản trị chậm. Những log C2/C3 thuộc project đo
trước, không phải log F2 của `DPGR_TB4`.

## Phần phần mềm đã chuẩn bị

- `RadioOwner` ghi `message_id`, chiều request/response và peer cho SD RX,
  timeout, response gửi và response khớp. Response bị replay/stale/expired
  không được ghi là khớp. Chỉ `SD_REQUEST_SCHEDULED` không chứng minh peer RX.
- Có bootstrap WFD ban đầu trong chính `RadioOwner`: GO gửi
  `P2P_GROUP_ADD`, Client chỉ `P2P_CONNECT` đến `initial_go_id` sau khi
  thấy đúng GO qua discovery. Lệnh được chấp nhận **chưa** được tính là
  membership; phải có `P2P-GROUP-STARTED`. Cờ
  `radio.auto_form_initial_group` mặc định tắt và `dpgr_ops preflight` vẫn
  chặn bật radio khi chưa có audit watchdog/restore hợp lệ.
- `ImageTransport` xác minh IP local vẫn nằm trên interface WFD khi socket
  kết nối/nhận, và ghi `WFD_SOCKET_TX/RX` với interface, địa chỉ hai đầu,
  loại message. Các lệnh quản trị Tailscale/SSH không thay đường ảnh.
- `tools/f2_audit.py` ghép hai log GO theo `message_id`: request được lên lịch,
  RX request ở GO đích, GO đích gửi response, RX response và match ở GO nguồn.
  Đòi run ID, code hash và config hash đồng nhất; báo số giao dịch, loss,
  RTT median/max và timeout theo hai chiều. Với Client,
  báo STATUS nhận ở A, ảnh RX/hash và APP_ACK, median goodput; chỉ ghi đủ
  bằng chứng F2.2 nếu có SD RX/response thực nằm trong khoảng GO A đang nhận
  ảnh, và socket log khớp interface nhóm. Muốn **đánh giá mức suy giảm** vẫn
  cần chạy cặp baseline không SD và block SD dưới cùng vai/vị trí/tải.
- `tests/test_f2_evidence.py` kiểm hai chiều wire bằng chính parser/encoder
  của `RadioOwner`, bootstrap khởi tạo và chứng minh auditor từ chối trường
  hợp chỉ có handle. Toàn bộ 15 unit test của project qua trên máy chủ; đây
  là kiểm phần mềm.

## Bằng chứng Pi trước đó chỉ để chọn phép đo

Trong `DPGR/calibration/three_pi/C2_STATUS.md`, cặp Pi 4B–Pi 5 cùng một vị trí
đã có SD hai chiều, nhưng block phát đồng thời đầu chỉ khớp 3/6 và 4/8;
block đơn hướng sau đạt 14/14, 12/13, 7/8 tùy chiều/cỡ gói. Dưới SD,
Client→GO 50 KiB giảm từ 525 xuống 158 kb/s ở một bố trí và từ 715 xuống
283 kb/s ở bố trí đảo vai. Đó là lý do F2.2 cần đo hai chiều **đang có tải**
và giữ cả run lỗi, không chọn `sd_timeout_s=20` hoặc lease 30 s làm chuẩn
đảm bảo chỉ vì một vài run đạt. Chưa có bán kính phủ đo bằng thước.

## Cách chốt F2.1 ở hiện trường

1. Hoàn thành F0 trên từng TB4: snapshot/profile quản trị, watchdog độc lập,
   restore thử, Pi 4B/driver/kênh và đồng hồ. Dùng cùng mã/config hash và run ID.
2. Trên hai GO, sau preflight F0, bật `radio.enabled` và
   `radio.auto_form_initial_group`, đặt `p2p_device` đúng máy, dùng cùng
   kênh. Khởi động agent và chờ `GROUP_OBSERVED role=GO` ở **cả hai**.
   Bootstrap đã có trong mã nhưng chưa xác nhận trên Pi/TB4; nếu tạo nhóm
   lỗi phải lưu run và sửa trước, không đánh dấu F2 chỉ bằng lệnh được nhận.
3. Cho mỗi GO phát `GO_HELLO` đến GO kia trong vài phút. Giữ bản gốc của cả
   hai `manifest.json`, `events*.jsonl`, `metrics*.jsonl`, đối chiếu SHA-256.
   Kiểm RX request/response hai đầu và chạy:

   ```bash
   python3 tools/f2_audit.py --logs-root evidence/f2 --run-id RUN_ID \
     --go-a R1 --go-b R2 --output evidence/f2/RUN_ID/f2-audit.json
   ```

4. Báo số scheduled/RX/matched/timeout, RTT P50 và max **cho từng chiều**,
   payload bytes, số lần peer cache mất, kênh/điều kiện vị trí. Không loại
   run timeout. Chỉ sau phân bố nhiều lượt mới chọn SD retry/lease/slot guard.

## Cách chốt F2.2 ở hiện trường

1. Giữ hai GO như F2.1, thêm một Client thuộc A. Đầu tiên chạy block ảnh
   JPEG mẫu và STATUS trên A–Client khi **không** phát SD; sau đó cùng vai,
   vị trí và chu kỳ ảnh chạy block A↔B SD hai chiều. Dùng run ID khác cho
   baseline và loaded, lưu cả thất bại. Client gửi ảnh cho **GO A** để log
   `IMAGE_RX_VERIFIED` nằm ngay ở A; khối ảnh đủ dài/lặp để thật sự chồng
   lấn hoạt động SD.
2. Kiểm `WFD_SOCKET_TX/RX` gắn interface nhóm `p2p-*`, địa chỉ local thuộc
   interface đó, STATUS_RX, IMAGE_RX_VERIFIED và APP_ACK/hash. Từ log cùng
   GO A, xác nhận SD RX/matched nằm trong khoảng nhận ít nhất một ảnh.
3. Chạy auditor với `--client R3`, so baseline/loaded về SD hai chiều, ảnh
   đúng hạn, goodput, mất ACK, thời gian giao dịch và disassociation. Nếu
   không chồng lấn, không có ảnh ACK, hoặc một chiều SD không khớp, ghi FAIL
   và sửa adapter/nhịp FIND trước khi F2.3.

**Đã chốt cho F2.2:** bootstrap và restore trên R1/R2/R5, Client/ảnh WFD thật,
cặp baseline–loaded có audit/hash và chồng lấn SD/ảnh thực. **Còn mở:** kiểm
độ lặp và độ tin cậy SD (F2.1b), ảnh hưởng off-channel có ý nghĩa thống kê,
và tham số hiệu chuẩn từ nhiều block cùng tải; một cặp block không đủ để kết luận.
