# Poster lên object storage: MinIO ở dev, R2 ở production

Ngày: 2026-12-16 · Cỡ việc: thay đổi nhỏ · Thay cho mục 2 của bước 3.1 trong `docs/roadmap.md`

## Vì sao

Poster đang ghi vào thư mục `uploads/` trên máy chạy app. Có hai container API thì máy này không thấy ảnh máy kia ghi (#42), và poster cũ không bao giờ bị xoá (#41). Bạn muốn **dev cũng dùng object storage**, không giữ đường ghi đĩa local, để dev chạy đúng đường code như production.

## Mục tiêu

- Một đường code duy nhất qua giao thức S3 (`boto3`). Dev, test và production chỉ khác cấu hình.
- Dev và test chạy MinIO trong `docker-compose.yml`. Production chạy Cloudflare R2.
- Thay poster thì xoá poster cũ.
- Storage lỗi thì trả 503 và dữ liệu không đổi.

**Không làm:** link upload thẳng từ trình duyệt (roadmap đã loại vì link ký sẵn của R2 không giới hạn được dung lượng), chuyển poster cũ (chưa có dữ liệu thật), resize ảnh, tạo bucket R2 và tên miền (việc tay, đã ghi ở mục "Cần có" của bước 3.1), CI (chưa có).

**Coi là hỏng dù vẫn chạy:** giữ khoá dòng hay kết nối DB trong lúc chờ mạng; production khởi động được khi thiếu cấu hình storage.

## Các cách đã cân nhắc

| Cách | Đánh đổi | Kết quả |
| --- | --- | --- |
| Image chính thức `minio/minio` | Không tải được nữa (`denied`, kể cả bản ghim `RELEASE.2025-09-07`). Repo đã bị khoá từ tháng 2/2026 | Loại |
| **A. MinIO qua `cgr.dev/chainguard/minio`** | Vẫn là MinIO, compose đơn giản. Bản miễn phí chỉ có tag `latest` nên phải ghim theo digest, và phụ thuộc vào việc Chainguard còn build tiếp | **Bạn chọn** |
| B. SeaweedFS | Đang được bảo trì, nhưng phải viết thêm file JSON cho key và quyền đọc ẩn danh | Phương án dự phòng, chỉ cần sửa compose |
| Giữ ghi đĩa khi `R2_BUCKET` trống (mục 2 cũ của roadmap) | Máy dev không cần gì thêm, nhưng dev chạy đường code khác production | Bạn loại |

## Thiết kế

**`app/storage.py`** (file mới) có hai hàm, giống như roadmap đã đặt tên:
- `save_public(key, data, content_type) -> url`: gọi `put_object` với `ContentType` và `CacheControl="public, max-age=31536000, immutable"`, rồi trả về `f"{MEDIA_BASE_URL}/{key}"`.
- `delete_public(url)`: chỉ xoá URL bắt đầu bằng `MEDIA_BASE_URL`. Lỗi thì ghi log chứ không ném ra.

Client `boto3` được tạo một lần cho mỗi process và gọi trong threadpool. Cấu hình kết nối lấy theo roadmap: `connect_timeout=5`, `read_timeout=15`, `max_attempts=3`.

**Cấu hình** đặt tên chung, không gắn với R2: `S3_ENDPOINT_URL`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, `S3_BUCKET`, `MEDIA_BASE_URL`. Cả năm đều mặc định rỗng, và `APP_ENV=production` sẽ từ chối khởi động nếu thiếu bất kỳ cái nào, giống cách đang làm với SePay. File `.env.example` ghi sẵn giá trị cho MinIO ở dev. Bỏ `UPLOAD_DIR` và bỏ phần gắn `StaticFiles` ở `/uploads`.

| | Dev | Production |
| --- | --- | --- |
| `S3_ENDPOINT_URL` | `http://localhost:9000` | `https://<ACCOUNT_ID>.r2.cloudflarestorage.com` |
| `S3_BUCKET` | `eventhub-media` | `eventhub-media` |
| `MEDIA_BASE_URL` | `http://localhost:9000/eventhub-media` | `https://media.<domain>` |

**`docker-compose.yml`** có thêm hai dịch vụ:
- `minio`: image Chainguard ghim theo digest, cổng 9000 (S3) và 9001 (console), có volume và healthcheck.
- `minio-init`: dùng `cgr.dev/chainguard/minio-client:latest-dev`. Phải là bản `-dev` vì bản thường không có shell. Container chạy một lần để tạo `eventhub-media` và `eventhub-media-test`, rồi mở quyền đọc ẩn danh trên cả hai.

**`upload_poster`** chạy theo thứ tự sau, để không giữ khoá hay kết nối DB trong lúc chờ mạng:
1. Kiểm tra chủ sở hữu và trạng thái, không khoá. Đọc file, kiểm tra dung lượng và loại ảnh như hiện nay. Gọi `commit()` để trả kết nối.
2. Gọi `save_public` với key `posters/{event_id}-{uuid4}.{ext}`. Nếu lỗi thì trả 503 `SERVICE_UNAVAILABLE`.
3. Kiểm tra lại trạng thái ngay trong lệnh ghi: `UPDATE ... WHERE status IN EDITABLE RETURNING id`, giống code đang làm dở trong repo. Cách này không giữ khoá. Nếu không còn dòng nào khớp thì xoá file vừa đẩy lên và trả 409 `INVALID_STATE`. Đây chính là hành vi `docs/api.md` đang mô tả.
4. Ghi `poster_url`, đặt `status="DRAFT"`, commit.
5. Gọi `delete_public(poster cũ)`. Việc xoá chỉ chạy sau commit.

**Test** chạy trên MinIO thật trong compose, bucket `eventhub-media-test`, giống cách test đang dùng Postgres và Redis thật:
- Upload xong thì `GET poster_url` trả đúng bytes và đúng `Content-Type`.
- Thay poster thì object cũ biến mất.
- Thay `save_public` bằng hàm báo lỗi thì API trả 503 và `poster_url` không đổi.
- Gửi duyệt sự kiện trong lúc đang đẩy ảnh thì API trả 409 và file vừa đẩy bị xoá.

**Tài liệu cần sửa:**
- `docs/roadmap.md`: dòng "Ảnh" trong bảng môi trường, mục 2 của bước 3.1, tên biến ở phụ lục env và thêm MinIO vào services của CI.
- `docs/scenarios.md`: #41 và #42 chuyển thành ✅.
- `docs/api.md`: thêm 503 cho `POST /poster`.
- `.env.example`.

## Đã kiểm tra khi lập kế hoạch

Mình đã chạy thử trên container tạm, ngày 2026-12-16:
- MinIO nhận `region_name="auto"`, nên không cần thêm `S3_REGION`.
- Image MinIO có `bash` nhưng không có `curl`, `wget` hay `grep`. Healthcheck vì vậy dùng `/dev/tcp` của bash.
- `/data` trong image có quyền 777, nên dùng volume có tên được.
- Lỗi mạng ném ra `BotoCoreError`, bucket sai ném ra `ClientError`. Hai loại này được coi là lỗi storage.
