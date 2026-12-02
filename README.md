# PayrollSuite v2.0 — Hướng dẫn sử dụng cho Kế toán

**PayrollSuite** là phần mềm hỗ trợ phòng Kế toán thực hiện 3 nghiệp vụ chính trên Windows một cách an toàn và chính xác:

1. **Chi hộ lương và Tạm ứng lương** (xuất tệp ngân hàng ACB và Ngoài ACB theo đúng mẫu gốc).
2. **Chấm công và Tăng ca (`B_CC+OT`)** kết hợp quản lý ngày lễ Việt Nam.
3. **Quản lý Danh sách nhân sự gốc, Báo cáo đối chiếu và Sao lưu / Khôi phục.**

---

## 1. Yêu cầu máy tính và Cách khởi chạy

### Yêu cầu máy tính
- Hệ điều hành **Windows 10 hoặc Windows 11 (64-bit)**.
- Đã cài đặt **Microsoft Excel** (bản chạy trên máy tính) để phần mềm xuất tệp `.xls` / `.xlsx` và kiểm tra đối chiếu công thức chính xác.

### Cách khởi chạy ứng dụng
1. Giải nén (nếu đang ở dạng tệp `.zip`) và mở thư mục chứa phần mềm.
2. Nháy đúp vào tệp **`PayrollSuite.exe`** để mở phần mềm (không cần cài đặt thêm công cụ phụ trợ).
3. **Lưu ý khi di chuyển sang máy tính khác:** Hãy chép **nguyên cả thư mục chứa phần mềm** (giữ nguyên cả tệp `PayrollSuite.exe` và thư mục `_internal` bên cạnh). Toàn bộ dữ liệu làm việc của bạn (cài đặt, lịch ngày lễ, danh sách nhân sự gốc, bản sao lưu, tệp xuất ngân hàng và nhật ký) sẽ được tự động tạo và lưu gọn trong thư mục **`data/`** nằm ngay cạnh `PayrollSuite.exe`.

### Tùy chỉnh giao diện và Cài đặt chung
- Thanh công cụ phía trên cho phép chuyển nhanh ngôn ngữ **VI / EN** và mở **Cài đặt** (biểu tượng bánh răng).
- Trong **Cài đặt**, kế toán có thể chọn: giao diện **Sáng** (dịu mắt) hoặc **Tối**, cỡ chữ **90% đến 140%** (phím tắt nhanh `Ctrl +`, `Ctrl -`, `Ctrl 0`), độ thoáng dòng, định dạng dấu phân cách hàng nghìn, hiển thị số 0, **Đổi tên VNI sang tiếng Việt có dấu khi xem trước**, cố định cột định danh, **Xác nhận trước khi ghi**, tự mở thư mục kết quả sau khi xuất và **Số ngày giữ bản sao lưu** (tối thiểu 7 ngày).
- Thanh điều hướng bên trái có nút **Thu gọn** (`Ctrl + B`) để mở rộng diện tích bảng số liệu.

---

## 2. Hướng dẫn sử dụng từng Tab nghiệp vụ

### Tab 1 — Chi hộ lương và Tạm ứng lương

**Mục tiêu:** Đọc số tiền từ Bảng lương tháng hoặc Bảng tạm ứng lương, điền sang tệp mẫu ngân hàng (ACB và Ngoài ACB) thành **tệp xuất hoàn toàn mới**, đồng thời tạo báo cáo đối chiếu `.xlsx`.

**Các bước thực hiện:**
1. Chọn chế độ **Lương tháng** (tệp có sẵn cột Số tài khoản) hoặc **Tạm ứng lương** (tệp không có cột Số tài khoản, phần mềm tự tra cứu từ Danh sách nhân sự gốc theo Số thẻ).
2. Bấm **Chọn tệp nguồn** và chọn Bảng lương hoặc Bảng tạm ứng. Phần mềm tự chọn sheet phù hợp nhất (ví dụ `HLCK05.26 (2)`), bạn vẫn có thể đổi sang sheet khác bằng danh sách chọn.
3. Chọn **Kỳ lương (Tháng / Năm)** và bật/tắt tùy chọn đồng bộ **Tiêu đề** và **Nội dung giao dịch** nếu cần.
4. Ở mục **Tệp mẫu ngân hàng đích**, thêm 1 hoặc nhiều tệp mẫu (ACB / Ngoài ACB). Nếu biểu mẫu có thay đổi vị trí cột, bấm **Ghép cột dữ liệu** để chọn lại cột chính xác.
5. Bấm **Phân tích**. Kiểm tra 4 thẻ tổng hợp ở đầu trang:
   - **Nhân viên ghi / nguồn**
   - **Tổng tiền chi dự kiến** (kèm tổng phần bỏ qua / chờ xác nhận)
   - **Tổng tiền thực tế trong tệp xuất** (bao gồm cả số tiền cũ giữ lại nếu có)
   - **Ngoại lệ chưa xử lý**
6. Kiểm tra danh sách ở ngăn **Ngoại lệ** bên phải. Bạn có thể bấm **Tra cứu mã** để xem giải thích đời thường cho toàn bộ mã **X1 đến X10**. Chọn phương án xử lý cho từng dòng (hoặc dùng **Xử lý nhanh theo nhóm** rồi xác nhận).
7. Khi toàn bộ ngoại lệ đã được xác nhận và không có lỗi chặn, bấm **Xuất tệp** → xác nhận trong hộp thoại. Phần mềm sẽ tạo tệp ngân hàng mới và tệp `BaoCao_DoiChieu_...xlsx` trong thư mục `data/output/`.

### Tab 2 — Chấm công (`B_CC+OT`) và Quản lý Ngày lễ

**Mục tiêu:** Tự động điền lưới chấm công Ca 1 (ngày công) và Ca 2/3/4 (tăng ca) trên sheet `B_CC+OT` sao cho khớp số liệu bảng lương đối chiếu, giữ nguyên 100% công thức cấu trúc của tệp.

**Các bước thực hiện:**
1. Bấm **Chọn tệp...** để chọn tệp bảng lương có sheet `B_CC+OT`.
2. Chọn **Kỳ chấm công (Tháng / Năm)** cần lập. Nếu đổi sang tháng mới, phần mềm tự động cập nhật kỳ ở `C2`/`C3` và công thức ngày dòng 5.
3. Khi cần chỉnh lịch nghỉ lễ của năm, bấm **Quản lý Ngày lễ**:
   - Xem đầy đủ ngày lễ cố định hằng năm (bao gồm 24/11), ngày nghỉ Tết/lễ theo năm và ngày đi làm bù.
   - Có thể Thêm, Sửa, Xóa, bật/tắt từng mục, bật/tắt nghỉ bù khi lễ rơi vào Chủ nhật hoặc bấm **Khôi phục mặc định**.
4. Bấm **Thiết lập chấm công** nếu muốn đổi chế độ phân bổ tăng ca (Tự động phân bổ hoặc Để trống) và giới hạn giờ tối đa mỗi ngày cho Ca 2, Ca 3, Ca 4.
5. Bấm **Phân tích** rồi kiểm tra cả 2 tab con:
   - **Đối chiếu bảng lương:** So sánh số liệu bảng lương gốc với kết quả phần mềm điền và cột Chênh lệch (những dòng có chênh lệch được làm nổi bật để bạn rà soát ngay).
   - **Chấm công (Lưới 31 ngày):** Hiển thị đầy đủ tiêu đề 2 dòng (Ngày và Thứ). Cột **Chủ nhật** tô nền xanh lá nhạt giống bảng Excel gốc, **Ngày lễ** tô nền xanh lam, **Ngày đi làm bù** tô nền tím nhạt.
   - Quy tắc ký hiệu ngày công: Phần mềm giữ nguyên chính xác phần lẻ ngày công (ví dụ `0,63`), điền `X` cho ngày công nguyên (kể cả ngày lễ hưởng lương), `N` cho nửa công và không xuất ký hiệu `"L"`. Bạn có thể nháy đúp trực tiếp vào từng ô trên lưới 31 ngày để chỉnh tay (Ca 2/3 tự chặn nhập vào ngày lễ và Chủ nhật).
6. Nếu đổi sang kỳ mới và có nhân sự trên `B_CC+OT` không nằm trong bảng lương đối chiếu, thanh nhắc màu vàng sẽ xuất hiện — bạn cần chọn tường minh **Giữ nguyên** hoặc **Xóa trắng công** trước khi ghi.
7. Bấm **Cập nhật tệp gốc (Tự động sao lưu)** và xác nhận. Phần mềm sẽ tự sao lưu tệp gốc, cập nhật đúng vùng ô chấm công và kiểm tra đối chiếu toàn bộ công thức ngay sau khi ghi.

### Tab 3 — Nhân sự gốc

**Mục tiêu:** Lưu trữ danh sách nhân sự chuẩn dùng chung để đối chiếu tài khoản ngân hàng (đặc biệt cần thiết cho Bảng tạm ứng không có cột Số tài khoản).

- **Tìm kiếm và Lọc:** Tìm nhanh theo Số thẻ, Họ tên (có dấu hoặc không dấu), Số tài khoản hoặc Bộ phận; lọc theo **Tất cả / Đang hoạt động / Đã ẩn**.
- **Thêm mới / Sửa / Ẩn hoặc Hiện:** Phần mềm giữ nguyên số 0 ở đầu Số thẻ và Số tài khoản, hỗ trợ mã nhân sự đặc thù như `4/7/2012`, đồng thời tự chặn trùng Số thẻ và trùng Số tài khoản.
- **Đồng bộ từ Excel (2 bước an toàn):** Bấm **Đồng bộ từ Excel** → chọn tệp nguồn và sheet → bấm **Xem trước thay đổi** để kiểm tra số người thêm mới, cập nhật hoặc cảnh báo trùng khóa → chỉ khi bấm **Xác nhận lưu** phần mềm mới cập nhật và tự tạo bản sao lưu trước khi lưu.
- **Lịch sử thay đổi:** Theo dõi rõ ai đã thêm, sửa hoặc ẩn/hiện nhân sự vào thời điểm nào.

### Tab 4 — Báo cáo và Sao lưu

- **Báo cáo đối chiếu gần đây:** Hiển thị danh sách các báo cáo `.xlsx` mới nhất. Chọn 1 dòng rồi bấm **Mở bằng Excel** hoặc **Mở thư mục**.
- **Bản sao lưu theo thời gian:** Quản lý tập trung toàn bộ bản sao lưu của Nhân sự gốc, Chi hộ lương và Chấm công.
  - **Khôi phục:** Chọn bản sao lưu cần lấy lại → bấm **Khôi phục** → chọn tệp đích và xác nhận. Phần mềm luôn kiểm tra độ toàn vẹn của bản sao lưu, chặn lệch đuôi tệp và tự tạo thêm một bản dự phòng cho tệp hiện tại trước khi khôi phục.
  - **Dọn bản sao lưu cũ:** Chỉ xóa các bản cũ quá số ngày cấu hình, đồng thời **luôn khóa bảo vệ tuyệt đối mọi bản dưới 7 ngày** và **luôn giữ lại ít nhất 1 bản gần nhất cho mỗi tệp gốc**.
- **Mở thư mục nhật ký:** Mở nhanh thư mục `data/logs/` khi cần xem hoặc gửi nhật ký kỹ thuật.

---

## 3. Các quy tắc an toàn bắt buộc cần nhớ

1. **Không bao giờ tự quyết định thay kế toán (đặc biệt là ngoại lệ `X5`):**
   - Khi một nhân sự có trong tệp ngân hàng mẫu nhưng **không có trong bảng lương hoặc bảng tạm ứng kỳ này**, phần mềm luôn cảnh báo và xếp vào mã **`X5`**, **tuyệt đối không chọn sẵn phương án** và tạm chặn nút **Xuất tệp**.
   - Kế toán phải chủ động chọn 1 trong 4 phương án:
     - **Bỏ qua:** Không ghi đè dòng này trên tệp xuất.
     - **Giữ nguyên:** Giữ nguyên giá trị hiện có của dòng này trên tệp xuất.
     - **Đặt 0:** Ghi số `0` vào ô số tiền *(lưu ý: nhiều ngân hàng sẽ từ chối lệnh có số tiền bằng 0)*.
     - **Xóa giá trị:** Xóa trống ô số tiền của dòng này trên tệp xuất.
   - Nếu chọn **Bỏ qua** hoặc **Giữ nguyên** đối với dòng đang có số tiền cũ trên tệp mẫu ngân hàng, màn hình sẽ hiện cảnh báo màu vàng và cộng rõ khoản tiền cũ này vào thẻ **Tổng tiền thực tế trong tệp xuất** để tránh chuyển nhầm.
2. **Bảo vệ tuyệt đối tệp mẫu gốc khi Chi hộ lương:**
   - Phần mềm **không bao giờ sửa trực tiếp tệp mẫu ngân hàng**. Mọi kết quả đều được sao chép sang tệp mới trong `data/output/`, sau đó kiểm tra đối chiếu từng ô và đối chiếu tổng cột số tiền thực tế. Nếu phát hiện dù chỉ 1 ô sai lệch, phần mềm tự động xóa tệp mới vừa tạo để bạn không bao giờ gửi nhầm tệp lỗi lên ngân hàng.
3. **Sao lưu tự động và Tự khôi phục khi Chấm công (`B_CC+OT`):**
   - Trước khi ghi vào tệp bảng lương, phần mềm luôn lưu một bản sao lưu có dấu thời gian trong `data/backup/` và giữ nguyên định dạng `.xls`/`.xlsx` gốc.
   - Sau khi ghi xong, phần mềm tự kiểm tra toàn bộ công thức cấu trúc, ngày dòng 5, bảng lương đối chiếu và 0 lỗi công thức mới. Nếu phát sinh bất kỳ lỗi nào, phần mềm **tự động khôi phục 100% nguyên trạng tệp gốc từ bản sao lưu**.

---

## 4. Xử lý sự cố thường gặp

| Tình huống gặp phải | Nguyên nhân phổ biến | Cách xử lý nhanh |
|---|---|---|
| **Báo tệp đang được mở hoặc bị khóa** | Tệp bảng lương hoặc tệp mẫu ngân hàng đang mở trong một cửa sổ Microsoft Excel khác. | Đóng tệp đó trên Microsoft Excel (nhớ lưu nếu cần), sau đó bấm **Phân tích** hoặc **Xuất tệp / Cập nhật** lại. |
| **Báo tệp chỉ đọc (Read-only)** | Tệp bị đặt thuộc tính chỉ đọc hoặc nằm trên thư mục mạng không có quyền ghi. | Nháy chuột phải vào tệp → chọn **Properties** → bỏ tích **Read-only** → bấm **OK**, hoặc chép tệp sang ổ đĩa trên máy để làm việc. |
| **Báo ô công thức chưa có giá trị tính sẵn** | Tệp `.xlsx` được xuất từ phần mềm khác chưa được Excel tính lại và lưu kết quả. | Mở tệp bằng **Microsoft Excel** → nhấn tổ hợp phím **`Ctrl + Alt + F9`** để Excel tính lại toàn bộ → nhấn **`Ctrl + S`** để lưu → đóng Excel rồi nạp lại vào PayrollSuite. |
| **Nút Xuất tệp bị mờ (chưa cho ghi)** | Còn ngoại lệ chưa chọn phương án (như `X5`, `X3`, `X1`) hoặc phát hiện lỗi chặn `X8` (trùng Số thẻ / trùng Số tài khoản / Số tài khoản hỏng dạng `2.434E+11`). | Đọc thông báo ở thanh dưới cùng và xử lý đủ các dòng ở ngăn **Ngoại lệ**. Với lỗi `X8`, sửa sạch dòng trùng hoặc số tài khoản hỏng trên tệp Excel rồi bấm **Phân tích** lại. |
| **Cảnh báo giao dịch ghi dở dang khi vừa mở phần mềm** | Lần chạy trước bị mất điện hoặc tắt máy đột ngột đúng lúc đang cập nhật tệp chấm công. | Bấm nút mở **Báo cáo và Sao lưu** trên hộp thoại để kiểm tra tệp bảng lương và dùng chức năng **Khôi phục** từ bản sao lưu gần nhất nếu cần. |
| **Cần xem chi tiết lỗi để gửi hỗ trợ kỹ thuật** | Phần mềm không hiện bảng thông số kỹ thuật rối mắt trên giao diện mà ghi đầy đủ ra tệp nhật ký. | Vào **Tab 4 — Báo cáo và Sao lưu** → bấm **Mở thư mục nhật ký** (thư mục `data/logs/`), gửi tệp nhật ký theo ngày mới nhất cho bộ phận hỗ trợ. |
