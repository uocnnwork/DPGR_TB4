# Phân tích lượt `dpgr-static15-20261205-a`

Lượt này cấu hình năm robot đứng yên, hai GO khởi tạo R1/R2, R3/R4 dự kiến vào R1, R5 vào R2. Mỗi robot đủ điều kiện được chạy 900 giây kể từ lúc nhóm ban đầu của nó sẵn sàng. Pi5 tham gia cụm R2 để nhận ảnh và video quan sát, tách khỏi thống kê nhu cầu chính.

## Mức độ hoàn thành lượt thử

| Robot | Nhóm quan sát được | Cổng khởi động | Thời gian từ cổng đến dừng | Ghi chú |
|---|---|---|---:|---|
| R1 | GO R1 | Quá hạn sau 300,8 s | Không có pha 900 s | Chỉ có R3 gia nhập rất muộn; thiếu R4. |
| R2 | GO R2, có R5 | Sẵn sàng sau 114,1 s | 902,0 s | Pha chính đủ thời lượng. |
| R3 | Client R1 | Sẵn sàng sau 259,3 s | 921,2 s | R1 dừng khoảng 12 s sau khi R3 đạt cổng; R3 mất đường truyền. |
| R4 | Không hình thành nhóm | Quá hạn sau 300,2 s | Không có pha 900 s | Invitation trả trạng thái 0 nhưng không xác minh được liên kết; nhánh PBC dự phòng cũng lỗi. |
| R5 | Client R2 | Sẵn sàng sau 81,2 s | 902,6 s | Pha chính đủ thời lượng. |

Vì không hình thành đủ hai nhóm dự kiến, lượt này **không phải phép đo hiệu năng hợp lệ của mạng DPGR năm robot**. Chỉ có cụm R2–R5 duy trì hoạt động đến hết pha 900 s. R3 chạy đủ thời lượng của riêng nó nhưng không còn GO nguồn sau khi R1 dừng.

## Nhu cầu và đường truyền chính

Log ghi 6 nhu cầu đã tạo thành gói (`JOB_RELEASED`): R2 có 1, R3 có 4, R5 có 1. Chỉ gói R2→R5 được đích xác minh nhận đủ, với độ trễ từ lúc chụp frame đến nhận đủ là **0,587 s**. Gói R5→R4 giữ HOLD vì không có thông tin GO quản lý đích. Bốn gói của R3 giữ HOLD vì không có đường truyền; 3 gói hết hạn trong lượt, gói cuối còn chờ lúc R3 dừng. Đây là số đếm thô của một lượt lỗi cấu hình, không dùng `1/6` làm tỷ lệ giao thành công đại diện cho cơ chế.

Trước bước tạo gói, R2 ghi 10 lần kích hoạt nhu cầu nhưng 9 lần `JOB_REJECTED`; R5 ghi 9 lần kích hoạt nhưng 8 lần bị từ chối. Tất cả 17 lần từ chối này mang `TimeoutError` khi đợi một frame camera mới tối đa 10 s, theo luồng sinh nhu cầu hiện tại. Chúng **không** có `job_id` và không nằm trong mẫu số 6 gói đã phát hành. R3 có 5 lần kích hoạt, 4 gói được phát hành và 1 lần chờ frame quá hạn.

R2 nhận được 6 phản hồi SD ghép với R1, RTT trong khoảng **4,84–38,33 s** (trung vị khoảng **8,98 s**). Điều này xác nhận có lúc hai GO trao đổi SD, nhưng không khắc phục được việc R1 thiếu Client khởi tạo và sau đó dừng. Không có bằng chứng về một giao dịch chuyển nhóm hoàn tất trong lượt này.

## Đường quan sát Pi5 và web

Pi5 không gia nhập R2 ở lần thử đầu. Sau khi mở lại cửa sổ WPS trên R2, Pi5 gia nhập được và trang web nhận diện R2/R5 trong cụm. Log Pi5 ghi **2 ảnh** từ R5, tổng **41.874 byte**, và **299 frame video**: 268 từ R2, 31 từ R5, tổng **3.719.837 byte**. Ảnh đến lúc 04:45:28 và 04:47:10; video được nhận từ 04:45:31 đến 04:47:11. Tần số đích đặt 10 FPS, nhưng thời gian giữa hai frame nhận liên tiếp có trung vị khoảng 0,17–0,19 s và có khoảng gián đoạn trên 19 s; cần đo riêng phiên video ổn định trước khi khẳng định FPS đạt được. Ảnh và video quan sát không cộng vào 6 gói nhu cầu chính.

## Tính toàn vẹn và cách dùng số liệu

Các `events.jsonl` đã tải về cho cả R1–R5 đều đọc được, số thứ tự tăng và kết thúc bằng `AGENT_STOPPED`. Pi5 có log truyền thông tương ứng. Bộ thu thập tự động xác nhận bản sao và dấu khôi phục của R2–R4. R1/R5 có đủ ba file `events.jsonl`, `metrics.jsonl`, `manifest.json` trên máy chủ nhưng thiếu file xác nhận khôi phục, nên `collection-audit.json` vẫn đánh dấu **chưa xác minh hoàn toàn**. Không thay trạng thái này bằng suy đoán từ việc SSH đã từng truy cập lại được.

Chỉ dùng lượt này làm bằng chứng kiểm tra tích hợp và chẩn đoán: cần xử lý cổng tạo cụm R1/R4, kiểm tra nguồn frame camera ở thời điểm sinh nhu cầu, và kiểm tra lại việc xuất dấu khôi phục cho R1/R5 trước một lượt đo hiệu năng chính thức.
