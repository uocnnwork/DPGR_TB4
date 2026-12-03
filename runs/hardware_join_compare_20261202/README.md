# Đo riêng gia nhập PBC và tái gia nhập bằng invitation trên TurtleBot 4

Ngày đo: 02/12/2026. R1 là GO, R2 là Client; cả hai đứng yên và chạy cùng agent `dpgr_tb4` của project chính (SHA-256 mã `c58bfd5e052968450beb5676e4addf759eb873f9730b9b5e0aaa40318f0f6294`). Tần số GO là 5200 MHz. Không sinh ảnh, không di chuyển, không chạy thuật toán đổi cụm. Thời gian tính bằng đồng hồ đơn điệu **trên R2** từ `WFD_INITIAL_JOIN_REQUESTED` đến sự kiện được nêu, nên không phụ thuộc đồng bộ giờ giữa hai robot. R1 nhận `STATUS_RX` là kiểm tra ứng dụng sau khi nhóm đã hình thành.

Hai lượt **PBC** dùng cấu hình WFD riêng theo lượt, không nạp bất kỳ profile persistent nào. Vì R1–R2 đã từng ghép cặp trước ngày đo, đây là phép đo *cold PBC không nạp hồ sơ*, tương đương đường gia nhập lần đầu của agent; không được gọi là lần đầu tiên hai thiết bị từng gặp nhau. Hai lượt **invitation** nạp profile persistent R1–R2 đã lưu, GO tắt PBC hoàn toàn. Sau mỗi lượt, agent và timer độc lập khôi phục `wlan0` về mạng quản trị.

| Lượt | Cách nối | Yêu cầu → nhóm WFD | Yêu cầu → STATUS gửi đầu tiên | GO thực nhận STATUS | Kết quả |
|---|---|---:|---:|---|---|
| `hw-pbc-r1r2-20261202a` | PBC, không nạp profile | 25,879 s | 28,972 s | Có | Thành công |
| `hw-pbc-r1r2-20261202b` | PBC, không nạp profile | 25,894 s | 28,859 s | Có | Thành công |
| `hw-invite-r1r2-20261202a` | Profile đã lưu, invitation, không PBC | 12,101 s | 13,885 s | Có | Thành công |
| `hw-invite-r1r2-20261202b` | Profile đã lưu, invitation, không PBC | Không có | Không có | Không | Thất bại |

Ở lượt invitation thất bại, R2 ghi `P2P-INVITATION-RESULT status=0` sau 3,925 s, nhưng **không** ghi `WFD_GROUP_STARTED`; R1 ghi `WFD_GROUP_REMOVED` và không nhận STATUS. Do đó không được tính lượt này là thành công chỉ dựa vào phản hồi invitation. Lượt invitation thành công nhận `status=0` sau 3,934 s, rồi mới hình thành nhóm và trao đổi STATUS. Hai lượt PBC đều có `WFD_WPS_PBC_ARMED` trên GO và không có invitation; cả hai lượt invitation đều có `WFD_CROSS_RUN_PBC_DISABLED` và không có `WFD_WPS_PBC_ARMED`.

Trung bình hai lượt PBC thành công là **25,887 s** từ yêu cầu đến nhóm. Một lượt invitation thành công mất **12,101 s**, nhưng tỷ lệ thành công invitation trong hai lượt mới chỉ là **1/2**. Mẫu quá nhỏ để khẳng định ưu thế trễ kỳ vọng hay độ tin cậy của invitation; khi dùng trong DPGR vẫn cần timeout và đường PBC dự phòng. Kết quả cũ trên R1–R2 (`runs/cross_run_profile_r1_r2/`) có 26,16 s cho lần PBC tạo hồ sơ và 12,09 s cho invitation thành công, chỉ dùng để đối chiếu xu hướng, không gộp vào thống kê bốn lượt này.

Tất cả log `events.jsonl`, `metrics.jsonl`, `manifest.json` đã được đối chiếu SHA-256 với robot (`audit.json`). Cấu hình runtime và robot, cùng file `R1.private-restore.json`/`R2.private-restore.json`, nằm trong từng thư mục run. Cả **8/8** bản ghi khôi phục trên hai robot đều có `verified=true`; sau lượt cuối, hai IP quản trị 10.11.57.171/172 hoạt động và không có phiên WFD riêng còn mở. Trên mỗi robot, cả năm hồ sơ GO vẫn tồn tại, mỗi hồ sơ có đúng một network và quyền `0600`. Phép PBC không làm thay đổi checksum hồ sơ; các lượt invitation chỉ cập nhật lại hồ sơ R1–R2 được sử dụng khi `wpa_supplicant` lưu cấu hình, không xóa hồ sơ nào. Nội dung khóa nhóm không được chép vào bộ kết quả.

File máy đọc: `measurements.csv`, `summary.json`. Hai lượt invitation chưa đủ để xác định nguyên nhân của `WFD_GROUP_REMOVED`; cần log supplicant chi tiết ở một đợt đo khác trước khi quy nguyên nhân cho radio, profile hay phần mềm.
