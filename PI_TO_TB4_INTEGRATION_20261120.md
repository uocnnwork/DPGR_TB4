# Đối chiếu cơ chế Pi → DPGR_TB4 (20/11/2026)

Mục tiêu là tái sử dụng đường radio đã chạy trên Pi, chỉ điều chỉnh các khác biệt đo được trên TurtleBot 4. Mọi lệnh điều khiển WFD của project chính vẫn thuộc một `RadioOwner`; ROS/DDS và mạng quản trị không chở bản tin DPGR.

| Thành phần | Mã/bằng chứng Pi | Trạng thái trong project robot |
|---|---|---|
| Tạo nhóm, khám phá, WPS PBC, IP tĩnh, khôi phục quản trị | `turtlebot4ComVerify/turtlebot4ComVerify/f2_runner.py`, `session.py`; pilot Pi parity | Đã tích hợp vào `private_wfd.py` và `radio.py`. R1↔R5 đã tạo nhóm hai chiều theo từng vai, có WFD IP/STATUS ứng dụng và restore; `F1_4_PRIVATE_WFD_RESULT_20261120.md`. Trên robot dùng kênh 5200 MHz vì phép thử 2412/full discovery không tìm thấy peer. |
| GO↔GO SD | `turtlebot4ComVerify/turtlebot4ComVerify/metadata.py` | Đã mang TLV protocol 255, P2P-device event/control, request–response, handle/transaction, timeout/cancel, kiểm peer và log RX vào `radio.py`. Đã đồng bộ lệch cửa sổ FIND theo node, trả lại response cache khi peer thử lại và chặn callback trùng dưới 500 ms như pilot Pi. Kênh 5200 MHz giữ theo bằng chứng robot. |
| Chuyển vai, tách/nhập cụm | `turtlebot4ComVerify/protocol_p4/pilot.py`, `adapter.py`, `protocol_p3/` | Pi đã chứng minh nguồn cho phép tách, leave/rejoin **cùng một GO vật lý đóng vai đích giả lập**, kèm IP và ACK ứng dụng. Đây chưa phải đổi GO thực giữa A và B hoặc thay GO của mạng 5 robot. `transactions.py` hiện mới có guard trạng thái; agent chưa gọi chuỗi detach/join/rollback. Không đánh dấu F2.3/F3.4. |
| Gói dữ liệu/ACK | `turtlebot4ComVerify/protocol_v1/`, `protocol_p4/adapter.py` | Project robot dùng ảnh JPEG thực và TCP cùng cụm trong `jobs.py`, `transport.py`, đã có kiểm hash/APP_ACK ở mã. Trên robot mới xác minh IP và STATUS; camera/job tắt trong run WFD, nên chưa có `IMAGE_RX_VERIFIED`/`APP_ACK` liên robot. F1.4 vẫn mở. |

## Bằng chứng GO↔GO trên R1/R5

Log gốc đã thu và kiểm SHA-256 trong `evidence/f2_1_collected_20261120/`:

| Run | R1 phản hồi SD khớp | R5 phản hồi SD khớp | Nhận xét |
|---|---:|---:|---|
| `f2-go-pair-20261120a` | 0 | 2 (2,75 và 16,60 s) | Có SD RX ở cả hai GO; chưa đủ phản hồi hai chiều. |
| `f2-go-pair-20261120b` | 0 | 0 | Nhánh thử dừng FIND khi chờ response làm mất SD RX; đã bỏ nhánh này. |
| `f2-go-pair-20261120c` | 1 (19,08 s) | 0 | Có SD RX ở cả hai GO; timeout/retry vẫn xảy ra. |
| `f2-go-pair-20261120d` | 1 (14,49 s) | 0 | Đã chạy mã đồng bộ Pi; R1/R5 đều nhận request, nhưng phản hồi R5→R1 không khớp. |

Không tính `P2P_SERV_DISC_REQ` trả handle hoặc `P2P_SERV_DISC_RESP` trả OK là đối tác đã nhận. Chỉ `SD_RX` và `SD_RESPONSE_MATCHED` được coi là bằng chứng. Lượt d đã chạy lại trên R1/R5; 3 file log mỗi robot thu và kiểm SHA-256, hai agent dừng sạch, SSH quản trị khôi phục. `f2-audit.json` vẫn báo `f2_1_evidence_complete=false`: R5→R1 không có response khớp. Kiểm tra `config_sha256` riêng vì hai node có file runtime khác nhau dù cùng lựa chọn radio; không dùng bất đồng hash này để che lỗi SD thực.

## Cách hoàn thiện theo đúng đường Pi đã kiểm

1. Tách nguyên nhân response thiếu trong lượt d: R5 đã gửi response cho request R1 thứ nhất nhưng không thấy R1 nhận; request thứ hai có `SD_RESPONSE_REPLY_TIMEOUT` và sau đó quá lease 30 s. Kiểm tra lại kích thước payload, lịch truy vấn song phương và command socket; thử một GO chủ động mỗi đợt như phép SD một chiều trên Pi trước khi lặp lại hai chiều. Đòi hỏi mỗi hướng ít nhất một request RX và một response khớp; đo timeout/RTT và giữ cả run lỗi.
2. Bật GO có Client và truyền một ảnh thật. Chỉ kiểm đường WFD cùng cụm, hash và APP_ACK trước khi thử tách; không dùng kênh quản trị để lách lỗi radio.
3. Tích hợp guard/permit của `protocol_p3` và lệnh leave/rejoin đã đo từ `protocol_p4` vào agent theo trình tự có kiểm trạng thái. Bước Pi với GO giả lập là cơ sở adapter, còn A→B hai GO thật phải có test riêng trước khi gọi MOVE thành công.
4. Sau khi MOVE hai GO đạt mới bật ADD_GO/REPLACE/demotion. Chính sách role tối ưu là phần thuật toán của project chính; pilot Pi chỉ cung cấp thao tác radio và ACK ứng dụng, không chứng minh chính sách phân tán 5 robot.

Không chép nguyên pilot Pi thành runtime: pilot có thời điểm, ID và GO đích giả lập khai báo trước. Project chính giữ job/roster/transaction phân tán; chỉ chuyển các thao tác radio và điều kiện xác nhận đã được đo.

## Đối chiếu F2.1a theo mã đang chạy (21/11/2026)

| Thao tác | Pilot Pi `turtlebot4ComVerify/turtlebot4ComVerify/metadata.py` | DPGR robot `dpgr_tb4/radio.py` | Kết luận |
|---|---|---|---|
| Socket lệnh và sự kiện | Dòng 418–427: hai socket riêng trên `p2p-dev-wlan0`, ATTACH trước `P2P_SERV_DISC_EXTERNAL 1` | Dòng 152–160; lớp `WpaControl` dòng 62–105 | Tương đương. Parent `wlan0` chỉ dùng FIND khi backend private. |
| Mã hóa TLV | `encode_tlv`/`decode_tlvs`, protocol 255, transaction byte và status response | `encode_sd`/`decode_sd` dòng 20–56 | Cùng khuôn TLV; envelope DPGR có run/nguồn/đích/lease/epoch thật thay state pilot cấu hình sẵn. |
| Định danh peer | Dòng 170–195 kiểm tên/địa chỉ P2P và schema | Dòng 451–473, 524–540 kiểm tên GO, alias MAC, src/dst/run, ReplayGuard | Không dùng IP quản trị làm định danh SD. |
| Một request pending | Dòng 268–294, không cấp request mới khi còn pending, có handle/cancel | Dòng 252–293, 375–388, một pending trên mỗi GO đích, timeout/cancel | Tương đương về giới hạn; robot vẫn giữ pending khi command reply timeout vì lệnh có thể đã phát. |
| Tìm kiếm và retry | Dòng 295–306 dùng FIND theo cửa sổ | Dòng 295–350 dùng FIND có offset theo robot và channel hint 5200 MHz | Khác do TB4 chỉ khám phá ổn định ở 5200 MHz trong phép thử; không gán 22 m hoặc 700 ms của mô phỏng. |
| Đáp request trùng | Dòng 198–233 lưu trạng thái, đáp retry, gộp callback trong 500 ms | Dòng 544–585 cache theo `(peer,message_id)`, đáp lại duplicate, gộp 500 ms | Đã đồng bộ. |
| Nhận phản hồi thật | Dòng 234–249 đòi transaction/seq/nonce đang chờ | Dòng 593–608 đòi transaction, message_id và replay hợp lệ; log `SD_RX`, `SD_RESPONSE_MATCHED` | `P2P_SERV_DISC_REQ` handle và `P2P_SERV_DISC_RESP` OK không được tính là đã giao. |

Lượt `f21-bidirectional-20261121a` trên R1/R5 (hai GO độc lập, không Client, không ảnh, không di chuyển) cho **2/5 phản hồi khớp mỗi hướng**. Log hai đầu và SHA-256 ở `evidence/f2_1_20261121/f21-bidirectional-20261121a/`; auditor báo `f2_1_evidence_complete=true`. RTT trung vị R1→R5 14,16 s, R5→R1 8,61 s. Mỗi hướng có 2 timeout trên 4 request đã hoàn tất, tức tỷ lệ mất phản hồi quan sát **50%**; request thứ năm bị kiểm duyệt lúc run kết thúc, không được tính vào mẫu số loss. Bản audit đã sửa định nghĩa nằm ở `f2-audit-v2.json`; file audit gốc tính cả mẫu bị kiểm duyệt nên ghi 60% và không dùng làm loss chính thức. Đây là bằng chứng có thể truyền SD hai chiều, đồng thời cho thấy độ tin cậy chưa đủ để mặc định thời gian lease ngắn hoặc coi handle là ACK. Các block một GO gửi `a`/`b`/`c` trước đó nhận request ở GO đích nhưng chưa có response khớp; `b` tạm ngưng FIND ở bên gửi, `c` thêm STOP_FIND ở bên đáp, đều không cải thiện. Hai block một chiều kéo dài `d` cũng 0/4 phản hồi khớp mỗi hướng. Chi tiết tại `F2_1_RESULT_20261121.md`; F2.1b về độ tin cậy vẫn mở.
