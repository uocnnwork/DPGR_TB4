# Lượt mạng tĩnh năm TurtleBot 4, dữ liệu nhị phân (02/12/2026)

## Phạm vi và cấu hình

R1/R2 làm GO; R3/R4 khởi tạo ở R1 và R5 ở R2. Cả năm robot đứng yên. Mỗi agent tự sinh nhu cầu ngẫu nhiên trung bình 80 s/lượt, chỉ giữ một nhu cầu chưa hoàn tất, tạo 65.536 byte nhị phân **tại thời điểm sinh nhu cầu** và lưu hash SHA-256. Hạn nhu cầu 230 s; mỗi agent chạy 450 s. WFD dùng 5200 MHz, cấu hình công suất 1 dBm hiện hành, SD trực tiếp giữa hai GO, hồ sơ persistent đã lưu và thử invitation trước PBC. Truyền dữ liệu và giao dịch MOVE dùng cùng đường mã chính như ảnh camera; chỉ nguồn payload được thay bằng nhị phân và mobility tắt. Không dùng camera.

Đây là kiểm tra tích hợp **DPGR-MOVE trên hai cụm tĩnh**. Bản chạy này chưa bật relay theo vị trí, tối ưu vùng phủ hay đổi vai; do đó không đại diện cho toàn bộ cơ chế đề xuất hoặc phép đo hiệu năng chính thức. Tham số mặc định `cross_run_no_pbc=false`: hồ sơ được nạp và invitation được thử, nhưng PBC vẫn là đường dự phòng. Event `WFD_INVITATION_RESULT(status=0)` chưa chứng minh một mình rằng liên kết dữ liệu đã hình thành; `GROUP_OBSERVED` và xác minh tầng ứng dụng mới là bằng chứng đó.

## Lượt đầu và lỗi phát hiện

`static-bin-20261202a`: đủ năm log và khôi phục quản trị, nhưng auditor **không đạt** vì `move_rollback_unconfirmed`. Có 10 nhu cầu, 1 đến đích. R3 rời R1, thấy liên kết WFD với R2, song bộ radio từ chối trạng thái khi một tệp cấu hình chứa hai mạng persistent; xác minh ứng dụng không hoàn tất và rollback không có chứng nhận. Lỗi không nằm ở payload hay hash. Log/audit gốc ở `evidence/full_static_binary_20261202/static-bin-20261202a/`.

Mã sau đó được sửa để chọn mạng persistent đang hoạt động khi Client đổi GO, giữ ID hồ sơ ban đầu để phục hồi, và không yêu cầu `SAVE_CONFIG` khi phiên có nhiều hồ sơ. Tệp R3–R1 được đưa về một mạng, lưu bản trước sửa trong thư mục hồ sơ riêng của R3. Các bước này có bằng chứng trong log và phép kiểm mã.

## Lượt chạy lại và kết quả

`static-bin-20261202b`: đủ log R1–R5; hash bản thu khớp bản trên robot; cả năm khôi phục mạng quản trị. Auditor F4.2 báo `passed=true`, `issues=[]`.

| Quan sát | Kết quả |
|---|---:|
| Nhu cầu nhị phân 65.536 byte phát sinh | 19 |
| Dữ liệu đến đúng robot đích, đúng byte/hash | 16 |
| Nhu cầu còn mở khi cửa sổ chạy kết thúc | 3 |
| SD request được GO nhận | 19 |
| SD response ghép đúng request | 13 |
| MOVE request / tách cụm / dữ liệu sau MOVE được chứng minh | 2 / 2 / 2 |
| Vi phạm do auditor phát hiện | 0 |

R3 chuyển R1→R2, R5 chuyển R2→R1. Cả hai đã có `GROUP_OBSERVED` tại GO đích, xác minh ứng dụng và dữ liệu đến đích sau chuyển. Hai GO và cả ba Client đều từng hình thành nhóm ban đầu. Trung vị thời gian từ `JOB_RELEASED` đến `IMAGE_RX_VERIFIED` ở 16 lượt đã giao là khoảng 1,30 s; min 0,05 s, max 190,15 s. Con số này trộn nhu cầu nội/ngoại cụm và **không** phải độ trễ riêng của quá trình join. Không lấy 16/19 làm DDR cuối cùng vì ba nhu cầu còn mở khi dừng, chưa hết hạn. Log/audit: `evidence/full_static_binary_20261202/static-bin-20261202b/`.

Trong lượt chạy lại, các Client khởi tạo đều nạp hồ sơ và phát `WFD_CROSS_RUN_INVITE_REQUESTED`; event invitation báo `link_verified=false` tại thời điểm nhận event, sau đó thành viên được xác nhận qua `GROUP_OBSERVED`. Không gán toàn bộ thời gian gia nhập cho riêng invitation. Hai lần chuyển GO còn dùng quy trình join/PBC hiện có; hồ sơ của GO đích chưa được nạp động cho Client chuyển.

## Bảo toàn hồ sơ và giới hạn còn lại

Sau lượt đạt audit, kiểm tra phát hiện `wpa_supplicant` vẫn tự ghi hai mạng vào tệp hồ sơ R3/R5 khi thoát, dù lệnh `SAVE_CONFIG` đã được bỏ qua. Đã lưu bản sao riêng, đưa hồ sơ R3–R1 và R5–R2 về một mạng và quyền 0600. Mã cuối tách **cấu hình phiên** khỏi **hồ sơ lâu dài**; tệp phiên có thể thay đổi khi chuyển GO mà không làm bẩn hồ sơ dùng lại. Bản sửa cuối đã qua 87 phép thử, đồng bộ/build trên cả năm robot, nhưng **chưa có lượt WFD phần cứng mới sau bản sửa cuối**. Do đó chưa đánh dấu việc bảo toàn hồ sơ qua nhiều lượt là đã xác minh trên phần cứng.

Lượt tĩnh này chứng minh đường hai GO/ba Client, SD, nhu cầu phân tán, truyền byte nội cụm và hai lần MOVE có dữ liệu đến đích. Nó không kiểm chứng di chuyển, relay tự chọn theo vị trí, đổi vai, hồi phục mất phủ khi đang chạy hay kết quả thống kê nhiều lượt. Các phần đó vẫn mở trong `task.md`.
