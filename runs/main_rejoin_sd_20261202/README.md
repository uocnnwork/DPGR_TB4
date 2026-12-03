# Khảo sát song song trên chương trình DPGR chính — 02/12/2026

Hai khảo sát cuối chạy **cùng lúc** trên bốn TurtleBot 4 đứng yên, cùng mã `dpgr_tb4` có SHA-256 `7feb6bcf6d0f387bdd787140366d53b4bb964c9b9ab155816dbbeb4ad9429291`. Không dùng runner radio của `turtlebot4ComVerify` để tạo kết quả cuối. Mỗi robot có timer khôi phục độc lập trước khi chuyển `wlan0` sang WFD. Mã được triển khai và build trong `/home/ubuntu/DPGR_TB4` trên từng robot.

| Khảo sát | Cặp | Run ID | Kết quả |
|---|---|---|---|
| Tái gia nhập GO đã biết | R1 GO, R2 Client | `main-rejoin-r1r2-final-20261202d` | Invitation thành công một lần; R2 tái gia nhập và STATUS ứng dụng trở lại |
| SD trực tiếp hai GO | R4 GO, R5 GO | `main-sd-r4r5-final-20261202d` | Hai chiều có request thực nhận và response khớp; còn timeout đáng kể |

Ở khảo sát tái gia nhập, R2 lập nhóm đầu tiên sau khoảng 27,4 s từ khi agent bắt đầu. Tại mốc thử, R2 rời GO cũ. Sau **4,34 s**, R1 nhận `P2P-INVITATION-RESULT status=0`; sau **12,23 s** R2 ghi `WFD_GROUP_STARTED` lần hai; sau **15,63 s** R1 nhận lại STATUS ứng dụng từ R2. Khoảng giữa STATUS cuối trước khi rời và STATUS đầu sau khi trở lại là **18,61 s**. R2 không đi qua `WFD_INVITATION_FALLBACK_PBC` trong lượt này. Kết luận invitation thành công dựa trên cả kết quả lời mời, nhóm WFD mới và bản tin ứng dụng, không dựa riêng vào lệnh điều khiển. GO dừng chuỗi mời sau cửa sổ cục bộ 12 s để không kéo dài tranh radio với PBC dự phòng; lần mời thứ hai đã được gửi trước khi GO thấy client trở lại. Đây là một phép xác nhận chức năng, chưa phải ước lượng phân bố thời gian/tỷ lệ thành công.

Ở khảo sát SD, R4→R5 có 3/6 request nhận response khớp, 2 timeout và 1 còn mở khi kết thúc; RTT trung vị của các lượt khớp **14,73 s**. R5→R4 có 2/6 khớp, 3 timeout và 1 còn mở; RTT trung vị **15,70 s**. Chỉ số này cho thấy đường SD hai chiều hoạt động nhưng không tin cậy tuyệt đối; khi dùng để chấp thuận chuyển cụm, agent phải giữ retry/timeout/HOLD như hiện tại. File `main-sd-r4r5-final-20261202d/f2-audit.json` có kiểm toán giao dịch đầu cuối.

Trước khi chốt, đã khảo sát hai biến thể để tìm lỗi: `main-rejoin-r1r2-20261202a` tại 5200 MHz gửi invitation nhưng không được nhận, R2 tái gia nhập bằng PBC sau 63,15 s kể từ khi rời nhóm; `main-rejoin-r1r2-listen-20261202c` bỏ lệnh `P2P_CONNECT ... auth join` trên client nhưng GO nhận `status=1` và R2 không tái gia nhập trong 155 s. Biến thể chỉ lắng nghe đã bị loại. Lượt ở 2412 MHz (`main-rejoin-r1r2-2412-20261202b`) không khám phá được GO ngay từ đầu nên không dùng để đánh giá invitation. Kết quả Pi cũ dùng Client mời để **dựng lại** nhóm persistent; mạng DPGR cần GO tiếp tục hoạt động cho các thành viên khác, nên phép thử Pi không thay thế bằng chứng robot này.

Log gốc của từng run nằm trong thư mục tên run, mỗi robot có `events.jsonl`, `metrics.jsonl`, `manifest.json`; `audit.json` của rejoin đối chiếu SHA-256 với robot, còn `collection-audit.json` và `f2-audit.json` kiểm tra SD. Bốn file `R*.restore.json` của hai run cuối đều ghi `passed=true`. Không có robot nào di chuyển hoặc phát sinh ảnh trong hai khảo sát này.
