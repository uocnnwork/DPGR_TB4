# Thời gian gửi dữ liệu trong cụm trên TurtleBot 4

Chạy `python3 results/hardware_all_transfer_times/audit.py` tại gốc project để tạo lại
`all_verified_transfers.csv` từ các bản log trong `evidence/`, `runs/` và `results/`.
Mỗi cặp `(run_id, robot_id)` chỉ lấy một bản log nếu có bản sao. Mỗi nhu cầu chỉ
đếm lần `IMAGE_RX_VERIFIED` đầu tiên tại đích, ghép với `JOB_RELEASED` và
`IMAGE_TX` cùng `job_id`. Không đếm ảnh quan sát gửi Pi 5, frame video, hay
nhu cầu chưa được đích xác minh.

`send_to_rx_s` tính từ `IMAGE_TX` **đầu tiên** đến `IMAGE_RX_VERIFIED`, vì vậy
bao gồm thời gian thử lại nếu có. `last_tx_to_rx_s` tính từ lần `IMAGE_TX` cuối
trước khi nhận đủ, để xem riêng lần gửi thành công. Hai mốc nằm trên các robot
khác nhau; số liệu chỉ có ý nghĩa khi đồng hồ các robot đã được đồng bộ. Đây là
thời gian ứng dụng, gồm chuyển tiếp qua GO nếu hai Client cùng nhóm, không phải
thời gian phát ở tầng vật lý.

Phân loại:

- `intra_no_move`: nguồn gửi khi đang cùng nhóm với đích, không có sự kiện
  `MOVE_DETACH_REQUESTED` của robot liên quan từ lúc phát hành nhu cầu đến lúc
  gửi. Một số log thiếu trạng thái nhóm tại đúng lúc phát hành; nhóm lúc gửi
  vẫn được xác nhận. Loại này gồm cả nhu cầu tạo trước khi hoàn tất gia nhập
  ban đầu, nên không được gọi tất cả là “cùng nhóm từ lúc sinh nhu cầu”.
- `post_move`: nguồn hoặc đích đã tách theo giao dịch chuyển nhóm sau khi nhu
  cầu được tạo; nguồn gửi khi hai bên đã cùng nhóm mới.
- `relay_after_move`: Client mang tin chuyển nhóm rồi gửi chặng cuối tới đích.
  Thời gian ở bảng chỉ là chặng cuối, không gồm chặng trao quyền giữ tin.

Tổng 321 log robot duy nhất cho 171 nhu cầu giao đủ dữ liệu: 162 `intra_no_move`,
7 `post_move` và 2 `relay_after_move`. Có 7 nhu cầu phải ghi `IMAGE_TX` hơn một
lần (6 nội nhóm, 1 sau chuyển nhóm).

## Toàn bộ 171 lượt nhận đủ, tách theo số lần gửi

Thời gian ở bảng dưới đây **chỉ** tính từ `IMAGE_TX` đầu tiên (ngay trước khi
nguồn bắt đầu gửi dữ liệu) đến khi đích ghi `IMAGE_RX_VERIFIED`. Không tính
khoảng từ lúc sinh nhu cầu tới lúc bắt đầu gửi. Các dải dung lượng chỉ để nhóm
số liệu dễ đọc; những lượt trong cùng dải không nhất thiết có kích thước bằng
nhau. Số liệu chi tiết của từng lượt nằm trong `all_verified_transfers.csv`.

### Chỉ một `IMAGE_TX`: 164 lượt

| Loại | Dung lượng thực tế (byte) | Lượt | Nhỏ nhất (s) | Trung vị (s) | Lớn nhất (s) |
|---|---:|---:|---:|---:|---:|
| Nội nhóm, không chuyển | 5.275–7.906 | 92 | 0,0067 | 0,0229 | 3,6778 |
| Nội nhóm, không chuyển | 8.699–11.898 | 42 | 0,0203 | 0,0361 | 3,0862 |
| Nội nhóm, không chuyển | 13.489–18.714 | 6 | 0,0316 | 0,0507 | 2,9917 |
| Nội nhóm, không chuyển | 65.536 | 16 | 0,0289 | 0,0759 | 2,4019 |
| Gửi sau chuyển nhóm | 8.866–10.739 | 4 | 0,0194 | 0,0272 | 0,0312 |
| Gửi sau chuyển nhóm | 65.536 | 2 | 0,0507 | 0,0677 | 0,0846 |
| Client mang tin, chặng cuối | 6.523–10.711 | 2 | 0,0370 | 0,0396 | 0,0422 |

Gồm 156 lượt nội nhóm, 6 lượt sau chuyển và 2 lượt Client mang tin. Nhỏ nhất
0,0067 s, trung vị 0,0314 s, lớn nhất 3,6778 s cho cả 164 lượt. Một
`IMAGE_TX` chỉ có nghĩa không thấy lần thử lại ở tầng ứng dụng; TCP/Wi-Fi có
thể truyền lại bên dưới mà log này không đếm được.

### Từ hai `IMAGE_TX` trở lên: 7 lượt

| Loại | Dung lượng thực tế (byte) | Lượt | Nhỏ nhất (s) | Trung vị (s) | Lớn nhất (s) |
|---|---:|---:|---:|---:|---:|
| Nội nhóm, không chuyển | 5.337–6.818 | 5 | 2,0282 | 2,3936 | 4,7232 |
| Nội nhóm, không chuyển | 10.213 | 1 | 2,0340 | 2,0340 | 2,0340 |
| Gửi sau chuyển nhóm | 8.753 | 1 | 2,0862 | 2,0862 | 2,0862 |

Gồm 6 lượt nội nhóm và 1 lượt sau chuyển. Nhỏ nhất 2,0282 s, trung vị
2,0862 s, lớn nhất 4,7232 s cho cả 7 lượt. Thời gian tính từ lần gửi **đầu
tiên**, nên bao gồm khoảng chờ rồi gửi lại; cột `last_tx_to_rx_s` trong CSV
cho biết riêng thời gian từ lần gửi cuối tới lúc đích xác minh. Cộng hai nhóm
trên được 171 lượt; trung vị chung là 0,0363 s, nhưng các kích thước gửi khác
nhau nên không dùng một giá trị duy nhất để so tốc độ.

### Lượt gửi một lần nhưng kéo dài

Chọn ngưỡng trên 1 s (hơn 30 lần trung vị 0,0314 s của nhóm một lần gửi):
32/164 lượt (19,5%) vượt ngưỡng, trong đó 13 lượt vượt 2 s và 4 lượt vượt
3 s. Nếu chọn ngưỡng trên 0,5 s thì có 38 lượt. Đây là ngưỡng mô tả để nhận
diện phần đuôi dài, không phải chuẩn lỗi giao thức.

Ở 32 lượt trên 1 s, bản ghi `WFD_SOCKET_RX` loại `IMAGE` gần nhất tại đích
được theo sau bởi `IMAGE_RX_VERIFIED` trong không quá 0,0783 s (29/32 trong
0,05 s). Có 12 lượt mà khoảng từ `IMAGE_TX` đến bản ghi `WFD_SOCKET_TX`
loại `IMAGE` kế tiếp trên nguồn ít nhất 0,9 s; hai dấu mốc này nằm cùng
robot nên không chịu sai lệch đồng hồ giữa robot. Tuy nhiên bản ghi socket
không chứa `job_id`, nên phép ghép với nhu cầu theo thứ tự thời gian chỉ là
xấp xỉ khi có nhiều phiên đồng thời. `WFD_SOCKET_TX` được ghi sau khi TCP
`connect()` thành công, còn `WFD_SOCKET_RX` được ghi sau khi bên nhận đọc
header. Vì vậy các
độ trễ lớn chủ yếu xuất hiện trước khi bên nhận xử lý payload; log hiện có
không tách được chính xác thời gian kết nối TCP, chờ radio và gửi header ở
mọi lượt. Trong lượt dài nhất (3,6778 s, 5.348 byte, R5→R2), nguồn ghi
`WFD_SOCKET_TX` sau `IMAGE_TX` 1,117 s; đích ghi `WFD_SOCKET_RX` sau khoảng
3,666 s và xác minh đủ sau đó khoảng 0,012 s. GO R2 bắt đầu `P2P_FIND` ngay
trước lượt gửi này. Hoạt động quét trên radio dùng chung là một nguyên nhân
có thể góp phần làm chậm, nhưng dấu mốc này chưa đủ để quy toàn bộ độ trễ
cho `P2P_FIND`.

## So sánh khi dung lượng trùng chính xác

| Dung lượng | Nội nhóm, không chuyển | Sau chuyển nhóm |
|---|---|---|
| 65.536 byte | 16 lượt: 0,029–2,402 s; trung vị 0,076 s | 2 lượt: 0,051 và 0,085 s |
| 8.907 byte | 2 lượt: 0,025 và 2,339 s | 1 lượt: 0,029 s |

Nhóm 65.536 byte có số mẫu đối chiếu tốt nhất nhưng chỉ có hai lượt sau chuyển.
Không thể suy từ đó rằng chuyển nhóm cải thiện tốc độ dữ liệu nội nhóm. Lượt
8.907 byte nội nhóm dài 2,339 s là một ngoại lệ; một giá trị dài không đại diện
cho tốc độ bình thường của liên kết.

## Tất cả lượt sau chuyển nhóm

| Run | Đường truyền sau chuyển | Byte | `send_to_rx_s` | Số lần `IMAGE_TX` |
|---|---|---:|---:|---:|
| `f23-move-20261122a` | R5→R1 | 8.753 | 2,086 | 2 |
| `f23-move-20261122b` | R5→R1 | 8.934 | 0,025 | 1 |
| `f23-move-20261122c` | R5→R1 | 8.866 | 0,019 | 1 |
| `f32-contention-20261122c` | R5→R1 | 8.907 | 0,029 | 1 |
| `static-bin-20261202b` | R5→R3 | 65.536 | 0,085 | 1 |
| `static-bin-20261202b` | R3→R2 | 65.536 | 0,051 | 1 |
| `wfd-s2-r3-20261128a` | R3→R1 | 10.739 | 0,031 | 1 |

Ở lượt đầu, lần gửi cuối chỉ mất 0,022 s; mức 2,086 s gồm cả thời gian giữa
hai lần thử. Hồ sơ `f23-move-20261122b` được phân tích trước đây có thứ tự sự
kiện giao thức chưa hợp lệ; thời gian giao dữ liệu đã xác minh vẫn được giữ,
nhưng không dùng lượt này để chứng minh thủ tục chuyển nhóm an toàn.

Hai lượt Client mang tin sau chuyển: 6.523 byte mất 0,042 s (`R4→R1`), và
10.711 byte mất 0,037 s (`R4→R1`). Chúng không cùng kích thước với các mẫu
65.536 byte nên được thống kê riêng.
