# handling-invoice-by-ai

Invoice AI Review dùng FastAPI với hai cấu hình lưu trữ local, SQLite và MySQL. Chạy các lệnh PowerShell tại thư mục gốc của repo.

## Demo local với SQLite

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
& .\.venv\Scripts\python.exe -m scripts.generate_samples
& .\scripts\start-local.ps1
```

Mở <http://127.0.0.1:8011>. Chọn `.local/samples/clear.pdf`, bấm **Extract fields**,
đối chiếu 7 trường với PDF, giữ đúng số `000184`, sau đó **Approve invoice**.
Tải lại trang để kiểm tra số đã lưu và mở **Extraction history** để xem đề xuất ban đầu.
Dùng `-Port 8012` với script nếu cần cổng khác.

Bản demo dùng Alembic để tạo schema trong `.local/invoices.db`. PDF gốc lưu ở
`.local/uploads`. Đặt biến môi trường `INVOICE_DATA_DIR` trước khi chạy nếu cần
chỉ định thư mục dữ liệu khác. Swagger ở `/docs`.

### Phạm vi trích xuất

- Nhận PDF một trang, dung lượng tối đa 5 MiB. PDF có lớp chữ dùng PDFium và
  quy tắc nhận dạng nhãn Việt/Anh để đề xuất bảy trường hóa đơn.
- Trên Windows, PDF chỉ có ảnh được đọc bằng Windows OCR với bộ nhận dạng đã
  cài trên máy. Đặt `$env:INVOICE_OCR_LANGUAGE = "en-US"` để chọn tiếng Anh.
  `scanned.pdf` là mẫu scan tiếng Anh. Chất lượng nhận dạng phụ thuộc vào độ
  rõ và ngôn ngữ có sẵn trong Windows.
- Tiền lưu dưới dạng thập phân, số hóa đơn giữ số 0 đầu. Trường chưa nhận ra
  để trống. Trước khi duyệt cần có nhà cung cấp, số và ngày hóa đơn, mã tiền
  tệ ba chữ cái và tổng tiền. Thuế và tiền trước thuế có thể bỏ trống.
- Bản duyệt được lưu riêng với đề xuất gốc. Trích xuất lỗi có thể thử lại.
  PDF nhiều trang, dòng hàng và bố cục thiếu nhãn nằm ngoài phạm vi demo.
- Toàn bộ luồng xử lý dữ liệu trên máy. Ứng dụng chạy ở loopback và dùng cho
  demo một người dùng.

### Kiểm tra

```powershell
& .\.venv\Scripts\python.exe -m pytest -q
```

Bộ test dùng SQLite tạm, kiểm tra upload, trích ba PDF có lớp chữ, sửa và duyệt,
lưu đề xuất gốc, số 0 đầu, kiểm tra trường thiếu, retry và yêu cầu đồng thời.
Các mẫu là hóa đơn giả lập do script tạo.

## Chạy local với MySQL

1. Tạo `.env` nếu chưa có. Đặt `MYSQL_ROOT_PASSWORD` và `MYSQL_PASSWORD` bằng giá trị local của bạn. Nếu volume MySQL đã tồn tại, dùng mật khẩu của tài khoản đã khởi tạo trong volume.
2. Nếu cổng `3307` đang được dùng, thêm `MYSQL_PORT=3308` vào `.env` hoặc chọn cổng trống khác. Compose và Python cùng dùng cổng này. Khởi động lại FastAPI sau khi đổi `.env`.
3. Khởi động Docker Desktop, cài thư viện và chạy migration.

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
docker compose up -d db
docker compose port db 3306
```

Chờ MySQL sẵn sàng rồi chạy các lệnh sau. Revision đầu tiên tạo `invoices` và `extraction_attempts`.

```powershell
& .\.venv\Scripts\python.exe -m alembic upgrade head
& .\.venv\Scripts\python.exe -m alembic current
& .\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

## Kiểm tra

Mở một cửa sổ PowerShell khác tại thư mục dự án khi FastAPI và MySQL đang chạy.

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
Invoke-RestMethod http://127.0.0.1:8000/health/db
& .\.venv\Scripts\python.exe -m alembic check
& .\.venv\Scripts\python.exe -m pytest -v
```

`/health` kiểm tra tiến trình FastAPI. `/health/db` trả `{"status":"ok"}` khi truy vấn MySQL thành công và HTTP 503 khi MySQL không sẵn sàng. Pytest kiểm tra hai endpoint mà không cần bật MySQL.

## MySQL trong Docker (PowerShell)

Chạy các lệnh sau tại thư mục dự án. Mở MySQL bằng tài khoản ứng dụng,
sử dụng mật khẩu đã cấu hình trong container:

```powershell
docker compose exec db sh -c 'MYSQL_PWD="$MYSQL_PASSWORD" mysql -u "$MYSQL_USER" -D "$MYSQL_DATABASE"'
```

Để kiểm tra tài khoản bằng quyền quản trị:

```powershell
docker compose exec db sh -c 'MYSQL_PWD="$MYSQL_ROOT_PASSWORD" mysql -u root'
```

Khi thấy dấu nhắc `mysql>`, chạy SQL:

```sql
SELECT User, Host FROM mysql.user WHERE User = 'invoice_app';
```

Gõ `exit` để quay lại PowerShell. Không chạy SQL trực tiếp tại dấu nhắc
`PS ...>`: PowerShell hiểu `SELECT` là lệnh `Select-Object`.

Nếu muốn tự nhập mật khẩu:

```powershell
docker compose exec db mysql -u root -p
```

Nhập giá trị `MYSQL_ROOT_PASSWORD` đã dùng khi khởi tạo database. Đây là
mật khẩu root của MySQL, khác với `MYSQL_PASSWORD` dành cho `invoice_app`.

Ứng dụng chạy trên máy Windows kết nối tới `127.0.0.1`, database `invoice_ai`,
user `invoice_app`. Cổng mặc định là `3307` trên Windows và `3306` trong container.

MySQL lưu dữ liệu trong volume `mysql_data`. Các biến `MYSQL_ROOT_PASSWORD`,
`MYSQL_PASSWORD`, `MYSQL_USER` và `MYSQL_DATABASE` chỉ thiết lập tài khoản và
database khi khởi tạo thư mục dữ liệu trống; sửa `.env` không tự đổi mật khẩu
của database đã tồn tại. Không xóa volume để xử lý lỗi đăng nhập nếu cần giữ dữ liệu.
