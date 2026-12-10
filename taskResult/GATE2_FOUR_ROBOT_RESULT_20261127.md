# Gate 2 — smoke relay WFD trên bốn TurtleBot 4, 27/11/2026

## Kết quả đã xác minh

Run `gate2-relay4-20261127b` dùng R2=GO A, R1=GO B và đích cuối, R5=Client nguồn tại A, R4=Client mang ảnh tại A; R3 không tham gia. Robot đứng yên; `features.relay=true`, `features.move=true`, `features.mobility=false`, `trial_force_case4=true` chỉ để ép kiểm đường relay, thời lượng 480 s. GO–GO dùng SD trực tiếp, còn ảnh đi qua WFD nội cụm. Mã agent trên cả bốn robot có cùng SHA-256 `d3380374ed17744f9485e6ac17233f2f51670ebaed97cba95fba4fbbfa4cc893`.

R5 tạo một JPEG 6.523 byte, `job_id=c1ff74e95e6023cfef53d875`, SHA-256 `84a0b8d597749e1112bb65b9412cf6901d23d7f2bff86003edb0d123b9380ae6`. R2 gửi `MOVE_REQUEST` cho R1 qua SD, R1 giữ chỗ R4 và R2 ghi `MOVE_ACCEPTED`. R5 gửi ảnh cho R4; R4 ghi `CUSTODY_VERIFIED` và R2 ghi `CUSTODY_GO_VERIFIED`. Sau `MOVE_LOCAL_QUIESCENT`/giấy phép và `MOVE_COMMIT_RX`, R4 mới ghi `MOVE_DETACH_REQUESTED`, gia nhập GO R1, xác minh ứng dụng và gửi ảnh. R1 ghi `IMAGE_RX_VERIFIED` cùng byte/hash. Từ `JOB_RELEASED` đến xác nhận ở đích khoảng 264,95 s; đây là **một smoke chức năng**, chưa phải số liệu hiệu năng đại diện.

Đã thu nguyên bốn log với hash khớp và kiểm toán `passed=true`, `issues=[]`, `delivered_at_destination=1`, `relay_delivery_proven=1`. R1/R2/R4/R5 đều về Wi-Fi quản trị. Bộ khôi phục ban đầu của R4 chạy trước khi DHCP cấp IP nên ghi `passed=false`; bản gốc được giữ ở `R4.restore.initial.json`. Kiểm tra lại sau khi IP xuất hiện ghi `passed=true`, và bộ thu log xác nhận. Auditor hiện ghi `source_expired_after_delivery=1`: R5 tự hết hạn bản job cục bộ sau khi R1 đã nhận đủ; đây không phải mất gói tại đích vì thiết kế không yêu cầu ACK xuyên cụm về nguồn. Đã sửa auditor để không tính trường hợp này là nhu cầu giao thất bại, thêm test và chạy 54/54 test đạt.

Chứng cứ: `runs/gate2-20261127b/relay-logs/gate2-relay4-20261127b/`, gồm `collection-audit.json`, `gate2-audit.json`, log/manifest bốn robot và báo cáo restore.

## Nhánh lỗi DENY đã xác minh

Run `gate2-deny4-20261127c` dùng cùng bốn vai nhưng R1 đặt `move_admission_policy=deny`, thời lượng 300 s. R5 đã có 10 frame camera mới khoảng 5 fps ngay trước khi dispatch và sinh một job `3ac648754d21c0ed4a6c8959`. R2 phát `MOVE_REQUEST` transaction `3178f498ccae80f4`; R1 ghi `MOVE_DENIED` với lý do `bounded_trial_denial` cùng transaction; R2 ghi `MOVE_HOLD` (`bounded_trial_denial` và `target_denied`). R4 không có `MOVE_DETACH_REQUESTED`; R1 không có `IMAGE_RX_VERIFIED`, nên nhu cầu không bị báo giao thành công sai. R2 có một request thử lại gần cuối cửa sổ, chưa có đáp án trước khi dừng; bằng chứng an toàn dựa trên transaction đầu tiên đã được ghép cặp.

Đã thu và đối chiếu hash đủ log R1/R2/R4/R5; bốn báo cáo restore đều `passed=true`, cả bốn IP quản trị truy cập được. `gate2-audit.json` ghi `passed=true`, `issues=[]`, `denied=1`, `hold_without_detach=1`, `delivered_at_destination=0`; có timeout SD rời rạc nhưng không làm đổi kết luận của transaction ghép cặp. Chứng cứ: `runs/gate2-20261127e/deny-logs/gate2-deny4-20261127c/`, camera tại `runs/gate2-20261127e/camera-probe-r5-now/`. **Gate 2 PASS ở phạm vi smoke bốn robot đứng yên.**

## Giới hạn và các lượt thử trước

`gate2-relay4-20261127a` tạo được GO/Client và trao đổi SD nhưng R5 chưa bật camera nên không sinh frame. Bật `/robot5/oakd/start_camera` rồi probe xác nhận 10 frame mới ở khoảng 5 fps trước run thành công. Camera R5 có thể ngừng phát sau một lượt WFD; phải kiểm tra lại trước mọi run.

Hai lượt DENY trước đó không tạo bằng chứng: `gate2-deny4-20261127a` bị trùng tên timer worker, `gate2-deny4-20261127b` không có frame mới. Chúng được giữ để giải thích quá trình sửa bộ thử, không dùng trong kết luận an toàn. Bộ dispatch hiện đặt tên timer bằng hash toàn run ID; run `c` đã xác minh nhánh DENY.

T2.1 đã PASS: ảnh trực tiếp R5→R2 trong `gate2-short-20261126a` được R2 xác minh 10.213 byte, SHA-256 `0ef654f8e1deb22b3d26f111a3a4ceba4b4a3bec79031e3dfc7b7f39644bddd8`. Đã chép đúng tệp JPEG nhận từ R2 về máy chủ và so mã băm ba nguồn: log `IMAGE_RX_VERIFIED`, tệp trên R2 và tệp máy chủ đều khớp. Tệp và biên bản: `runs/gate2-20261126a/verified-images/`. R2/R5 đã khôi phục mạng quản trị theo biên bản thu log.

Các lượt thử bốn robot này không xác nhận chọn case 4 tự động từ tọa độ thật, không kiểm di chuyển/Nav2, và không thay thế run năm robot hoặc đánh giá thống kê.
