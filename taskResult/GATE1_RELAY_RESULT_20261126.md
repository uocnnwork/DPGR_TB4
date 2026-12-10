# Gate 1 — relay mang ảnh qua hai cụm (kiểm bằng mã)

Ngày: 26/11/2026. Phạm vi: mã `DPGR_TB4` trên máy phát triển. R3 không khả dụng; Gate 1 không cần robot và **không khẳng định** đã có kết quả WFD trên phần cứng.

## Đường giao dịch đã nối

1. Nguồn tạo một `ImageJob` và giữ JPEG gốc. GO A nhận STATUS và chọn theo thứ tự: truyền nội cụm, nguồn sang B, đích sang A, Client rảnh mang bản sao sang B, hoặc HOLD. Vị trí chỉ lấy từ pose báo qua STATUS và GO_HELLO qua SD; snapshot quá hạn hoặc hình học không đạt biên an toàn sẽ bị loại. Vận tốc ước tính từ hai pose được dùng để kiểm lại vùng phủ trong ba giây tới.
2. GO A/B dùng `MOVE_REQUEST`/`MOVE_ACCEPT` hoặc `MOVE_DENY` với transaction, epoch, lease, job và trường case 4. B phải xác nhận chỗ và thành viên đích trước khi A giao ảnh. `features.relay` mặc định `false`.
3. Với case 4, ảnh đi từ S qua GO A tới C trên socket WFD của cụm A. C ghi JPEG cùng metadata custody (`job_id`, S/D/C, GO A/B, release/deadline, epoch, transaction, size/hash) xuống đĩa và kiểm SHA-256 trước `CUSTODY_ACK`. GO A chỉ gửi PERMIT sau khi nhận STATUS custody từ C và kiểm hàng truyền của C đã rỗng. C chỉ rời A sau PERMIT/COMMIT.
4. C gia nhập B, xác minh ứng dụng, rồi mới gửi JPEG tới D trong cụm B. D ghi `IMAGE_RX_VERIFIED` và `DEST_IMAGE_VERIFIED`; receipt tại D là bằng chứng giao nhu cầu. Timeout JOIN bắt đầu rollback; bản ảnh ở S và C không bị xóa. Case 3 dùng cùng đường MOVE nhưng GO đích cũ điều khiển D chuyển sang A.
5. Auditor ghép log theo `job_id`/transaction/hash, yêu cầu custody trước detach và chỉ tính ảnh đã đến đích. Nó báo lỗi nếu receipt relay thiếu custody hoặc thứ tự MOVE sai.

## Kết quả kiểm cục bộ

- `python3 -m unittest discover -s tests -q`: **53/53 PASS**. Có loopback năm node logic S/A/C/B/D qua hai nhóm, kiểm sai byte/hash/ACK custody, ghi custody bền vững và retry không nhân bản, case 1–5, đích chuyển cụm, DENY và rollback khi JOIN quá hạn. Các test đường ảnh/MOVE cũ vẫn PASS.
- `python3 -m compileall -q dpgr_tb4 tools tests`: PASS.
- Envelope SD mẫu: `MOVE_REQUEST` case 4 **551 byte**, `GO_HELLO` với ba robot có vị trí/vận tốc **457 byte**, dưới giới hạn `MAX_CONTROL_BYTES=768`. Đây là kích thước dữ liệu mẫu trong mã, chưa phải kết quả đo SD trên robot.

## Giới hạn và bước kế tiếp

Chưa có bằng chứng R1/R2/R4/R5 đã chạy cùng mã mới, chưa đo SD/association/JOIN hay ảnh thật từ camera trong đường relay. Gate 2 phải chạy preflight và một ảnh trực tiếp trước, sau đó một giao dịch relay đứng yên. Khi R3 chưa khả dụng, dùng R2=GO A, R1=GO B kiêm đích, R5=nguồn và R4=relay. Bố trí này xác minh đường giao dịch bốn robot; run năm robot đầy đủ chờ R3 trở lại.
