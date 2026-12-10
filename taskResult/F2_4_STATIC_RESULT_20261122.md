# Lượt tích hợp năm robot đứng yên `f24-static-20261122a`

Lượt này chạy R1/R2 làm GO, R3/R4 dự kiến vào R1, R5 dự kiến vào R2; 500 s/robot, không di chuyển, không đổi vai, nhu cầu ảnh ngẫu nhiên độc lập với khoảng trung bình 80 s và deadline 230 s. Đây là thử tích hợp tĩnh `DPGR-MOVE`, không phải F2.4 có di chuyển.

## Kết quả đã đối chiếu

- Đủ log gốc của R1–R5, hash từ robot khớp bản thu và cả năm đã khôi phục mạng quản trị. Auditor F4.2 `passed=true`, không thấy vi phạm bất biến giao thức trong các nhánh đã thực thi.
- R1/R2 tạo hai GO. R3 gia nhập R1 và gửi 132 STATUS tới R1. R5 quan sát được cụm R2 nhưng 10 lần gửi STATUS thất bại và sau đó mất cụm. R4 không có `GROUP_OBSERVED` và không gia nhập GO nào trong lượt này.
- SD giữa hai GO: 22 request được nhận, 6 response được nhận/ghép. Có trao đổi roster nhưng không phát sinh `MOVE_REQUEST`; nhánh MOVE và rollback là **chưa được quan sát**, không phải đã đạt.
- Tổng cộng 4 job ảnh được phát hành (R4: 2, R5: 2); 2 hết hạn và 2 còn mở khi kết thúc. Không có ảnh được ACK. R1/R2/R3 lần lượt có 4/6/7 lần `JOB_REJECTED` do không nhận được frame mới trong 10 s.
- Camera trước lượt thử trả ít nhất 10 frame mới trên R1, R2, R4, R5; R3 không có publisher. Trong lượt WFD riêng, R1/R2 không cung cấp frame mới cho agent; R4/R5 vẫn chụp được nhưng liên kết cụm không ổn định. Vì vậy chưa thể dùng lượt này để tính độ trễ truyền ảnh hay tỷ lệ thành công của thuật toán.

## Nguyên nhân gần và xử lý chờ kiểm chứng

GO bắt đầu quét SD sau 60 s dù mới có một Client hoặc Client tiếp theo đang xin gia nhập. Trong lượt này, R4 bắt đầu join gần đúng thời điểm R1 bắt đầu SD; R5 vào sau khi R2 đã bắt đầu SD. Điều này là bằng chứng thời gian về tranh chấp radio, chưa đủ để khẳng định là nguyên nhân duy nhất. Mã đã đổi để GO tôn trọng toàn bộ khoảng chờ SD lúc khởi tạo kể cả khi một Client đã vào; hồ sơ lượt kế tiếp dự kiến chờ 160 s và cho R4/R5 vào sớm hơn. Thay đổi đã qua 48 unit tests và được đồng bộ/build trong thư mục dự án trên năm robot, **nhưng lượt thứ hai chưa chạy vì robot đã offline**. Không coi đây là bản sửa đã chứng minh trên phần cứng.

Cần làm khi robot hoạt động trở lại: xác minh lại nguồn camera R1–R3 trong WFD private; chạy lại năm robot với một run ID mới và đối chiếu join/STATUS trước khi đánh giá MOVE. Nếu R4 hoặc R5 vẫn mất cụm khi GO bắt đầu SD, phải khảo sát tác động của discovery lên liên kết trước khi thu KPI chính.

Ngày 22/11, khi robot đã offline, kiểm tra Tailscale thấy `uoc02` (Pi 4B) và `pi5-white` (Pi 5) có SSH; `uoc03` offline khoảng ba ngày. Hai Pi này chỉ thay được phép kiểm cặp GO↔GO SD hoặc GO–Client WFD/STATUS đứng yên bằng bộ Pi đã có; chúng không tái hiện topology hai GO + Client cần cho MOVE, càng không tái hiện năm robot, camera OAK-D hay ROS/FastDDS của R1–R3. Không dùng dữ liệu Pi để đánh dấu nhánh F2.4 hay lỗi camera robot đã khắc phục. Hồ sơ Tailscale của máy chủ đã được khôi phục về `e685` sau khi kiểm tra Pi5.

Log và audit: `evidence/five_static_20261122/f24-static-20261122a/`. Bộ chạy: `tools/f2_4_stationary_trial.py`. Lượt `f24-static-20261122b` mới chỉ được gọi tới màn hình nhập SSH và đã hủy; không có prepare/dispatch hay thay đổi radio do lượt này.
