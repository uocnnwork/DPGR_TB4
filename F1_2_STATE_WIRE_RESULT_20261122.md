# F1.2 — định danh trạng thái và bản tin điều khiển

Ngày chốt: 2026-11-22. **Checkpoint F1.2 PASS** cho đường state/wire trên ba TurtleBot 4 đứng yên. Kết quả này không phải phép thử MOVE hoặc độ tin cậy SD cuối cùng.

## Phạm vi và bản tin

- R2 là GO A, R5 là Client của R2, R1 là GO B. Radio WFD riêng kênh 5200 MHz; robot không cần nằm trong map và không di chuyển. Mã cài thực thi trên cả ba robot có SHA-256 `b84905954044a4bb1b5a6cf00fe83fe0d6c6c76624560e3f07bba20f10d9dbf2`.
- Client gửi STATUS qua socket WFD nội cụm với `run_id`, `source`, `group_id`, danh sách job (`job_id`, đích, byte, deadline) và SHA-256 của danh sách ở dạng JSON canonical. GO chỉ nhận STATUS khi Client đã được xác nhận thuộc nhóm hiện tại, địa chỉ nguồn đúng WFD và digest khớp nội dung. STATUS không dùng envelope SD vì đây là bản tin IP *sau association*.
- GO↔GO dùng envelope SD v1 gồm `run_id`, nguồn/đích, `boot_id`, `seq`, loại bản tin, `group_id`, `group_epoch`, `transaction_id`, thời điểm gửi và hạn lease. Parser giới hạn kích thước và kiểm schema/kiểu. `ReplayGuard` kiểm run/đích, thời hạn, epoch và bản tin lặp trước khi gọi agent; response còn phải khớp transaction đang chờ. Tên GO khám phá qua WFD chỉ giúp chọn peer, **không** tự tạo roster/giấy phép chuyển.
- Agent GO học thành viên của GO khác từ `GO_HELLO` đã **nhận và chấp nhận** qua SD, với lease có hạn; `RosterCache.owner()` trả không có chủ khi đã hết hạn. GO đánh giá nhu cầu Client và ghi lý do nhưng F1 không cấp `PERMIT`. Quy tắc thực sự detach/join và admission nằm ở F2.3.

## Bằng chứng lượt thực `f12-wire-20261121a`

Lượt chạy 180 s, log gốc tại `evidence/f1_2_20261121/f12-wire-20261121a/`. Cả ba robot có `collection-audit.json` xác minh hash file gốc và `.restore.json` báo khôi phục mạng quản trị đạt. `f1-2-audit-v2.json` kiểm lại SHA-256 của bản đã thu và trả `passed=true`, không có issue:

| Điều kiện | Kết quả |
|---|---:|
| STATUS R2 nhận từ R5 | 43 |
| STATUS chứa ít nhất một nhu cầu ảnh | 16 |
| Đánh giá nhu cầu tương ứng của GO A; `detach_permitted=false` | 16 |
| Lần R2 học roster R1 sau SD RX được chấp nhận | 6 |
| Lần R1 học roster R2 sau SD RX được chấp nhận | 8 |
| Bản SD R2→R1 scheduled / response nhận-khớp / timeout / cuối run | 4 / 1 / 2 / 1 |
| Bản SD R1→R2 scheduled / response nhận-khớp / timeout / cuối run | 5 / 4 / 0 / 1 |
| Socket STATUS gắn interface nhóm `p2p-*` | 86 sự kiện TX/RX |
| Bản SD RX lặp ở R1 | 6; không tạo roster từ các bản lặp này |

Audit ghép `STATUS_RX` với callback `CLIENT_DEMAND_RX` theo số job/digest/thứ tự, yêu cầu ít nhất một bản có job thật, yêu cầu mỗi `ROSTER_LEARNED_FROM_SD` phải nối tiếp SD RX được chấp nhận ở đúng peer, và yêu cầu R1 nhận roster có R5 thuộc R2. Với SD hai chiều, audit F2.1 đối chiếu request ở GO đích, response gửi, response nhận và match bằng `transaction_id`; không coi handle của supplicant là bằng chứng truyền thành công.

Lượt này không có SD event nằm **đúng trong khoảng nhận một frame ảnh**, nên auditor F2.2 trả `f2_2_evidence_complete=false`. Điều đó không làm F1.2 FAIL: phép chồng lấn ảnh/SD đã đạt riêng ở `f22-loaded-20261121a` và không phải tiêu chí state/wire. Lượt F1.2 vẫn có 18 ảnh nhận và ACK, nhưng không dùng số ảnh này làm chỉ số hiệu năng mạng.

## Kiểm thử lỗi và giới hạn

- Unit test với chính encoder/parser/`RadioOwner`: sai run/đích, lease hết hạn, epoch cũ, response lặp và digest STATUS sai đều bị từ chối. Response hết hạn không xóa transaction hợp lệ đang chờ; response hợp lệ sau đó được nhận đúng một lần. Có kiểm cache roster hết hạn, không học từ yêu cầu chỉ được lên lịch và auditor từ chối log đã sửa sau khi thu. `python3 -m unittest discover -s tests`: **27/27 đạt**.
- Không tạo bản tin SD cố ý sai trên radio thật để tránh gây nhiễu run chung; bằng chứng lỗi là kiểm thử phần mềm với cùng đường parser/guard, còn bản tin lặp xuất hiện tự nhiên trong log thật. Không tuyên bố đã thử detach/rejoin hoặc resilience trước hành vi đối kháng. F2.3 phải nối guard với admission/reservation và xác minh HOLD trước detach, rollback sau detach.
- Timeout SD vẫn đáng kể và bất đối xứng. F2.1b tiếp tục khảo sát retry/lease; F1.2 chỉ chốt tính đúng của state/wire và đường truyền có thật.
