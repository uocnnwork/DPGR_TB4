# Xác nhận đường WFD từ mã Pi trên R1 và R5 — 2026-11-20

## Phạm vi và kết luận

Mã Pi đã chạy thành công trên hai robot theo cả hai chiều GO/Client ở 5200 MHz: lượt `tb4-pi-parity-20261119-113517` (R5 GO, R1 Client) và `tb4-pi-parity-20261119-114030` (R1 GO, R5 Client). Cả hai lượt có WPS, IP WFD và UDP ổn định, rồi khôi phục mạng quản trị. Dò 2412 MHz không phát hiện GO trong hai chiều, dù hai robot ở gần nhau. DDS và camera không nằm trên đường khám phá P2P này.

Đường kết nối của Agent DPGR đã được thay bằng chuỗi đã kiểm trên Pi: quản lý radio tạm thời bằng private `wpa_supplicant`, GO tạo nhóm 5200 MHz và mở WPS PBC, Client `P2P_FIND freq=5200 delay=500` rồi `P2P_CONNECT ... pbc persistent join freq=5200`, cấp IPv4 tĩnh trên interface WFD, xác nhận membership từ sự kiện nhóm, và đặt timer độc lập khôi phục profile quản trị. Phản hồi `P2P_CONNECT` quá 3 giây được coi là **đang xử lý**; không phát lại lệnh dò khi join còn chờ. GO chưa quét SD trong lúc client đầu tiên đang gia nhập. Các thay đổi nằm trong `dpgr_tb4/private_wfd.py`, `dpgr_tb4/radio.py`, `tools/wfd_private_restore.py`, `config/runtime.yaml`; file thử, build và log trên robot chỉ nằm dưới `~/DPGR_TB4/`.

Lượt Agent `f1-private-20261120d` xác nhận R1 là GO `10.77.1.1`, R5 là Client `10.77.1.6`; cả hai ghi cùng group ID `1596856d2ea48ae5c14e` trên `p2p-wlan0-0`. R1 ghi `LOCAL_MEMBER_ADMITTED` và nhận 16 STATUS từ R5; R5 gửi 16 STATUS, không có `STATUS_SEND_FAILED`. Hai đầu không có `WFD_RX_REJECTED`, kết thúc sạch, timer khôi phục đúng profile và IP quản trị `.171/.175`. Log ba file mỗi robot được sao chép và đối chiếu SHA-256 với bản trên robot trong `evidence/f1_4_private_collected_20261120/f1-private-20261120d/pair-collection.json`.

Trên TurtleBot, kiểm tra interface qua tiến trình `ip` ở mỗi gói TCP từng gây quá hạn và tắc handler; mã nay hỏi địa chỉ trực tiếp qua kernel. GO kiểm tra IP client bằng bảng ARP kernel và MAC đã nhận từ sự kiện `AP-STA-CONNECTED`, thay vì chờ `iw station dump` trong handler. Đây là điều kiện chấp nhận STATUS của thành viên đã association, không phải kênh giao tiếp qua Wi-Fi quản trị.

## Giới hạn và việc tiếp theo

Lượt này chủ động tắt camera, job ảnh và di chuyển. Do đó chưa có bằng chứng `IMAGE_RX_VERIFIED`/`APP_ACK`, chưa đóng F1.4 toàn phần và chưa xác nhận 5 robot hay SD giữa hai GO. Cần tiếp tục F1.4 bằng frame thật khi camera sẵn sàng; song song có thể kiểm F2.1 GO↔GO SD trên R1/R5, rồi F2.2 khi thêm Client. Phải giữ timer restore và thu log hai đầu ở mỗi lượt radio.
