# Mở rộng quy mô: từ 1.000 lên 10.000–30.000 người dùng đồng thời

Tài liệu này phân tích EventHub cần thay đổi gì để chịu được 10.000–30.000 người dùng đồng thời trong một đợt mở bán. Phân tích dựa trên code ngày 13/12/2026. Đây là bước trung gian giữa hiện trạng (một VPS, mục tiêu 1.000 người dùng đồng thời với p95 dưới 500 ms) và quy mô CTicket (300.000 người) trong [thiết kế tham khảo](reference-design-cticket.vi.md).

Các con số tải dưới đây là **ước tính từ code**. Ngày 21/12/2026 đã đo thật trên staging, ở 1.000, 10.000 và 100.000 người ([roadmap 6.2](roadmap.md#62-đo-mốc-1000-khách-trên-staging)): mốc 1.000 đạt, mốc 10.000 chưa. Chỗ nghẽn đúng là phần trước cổng hàng chờ như mục 1 dự đoán, nhưng giới hạn là CPU của process API, không phải Postgres: hai process trả lời được khoảng 1.700 lượt poll mỗi giây, đủ cho khoảng 15.000 người chờ. Đo lại ngày 23 và 24/12/2026 với bốn process trên 4 nhân thật: mốc 10.000 đạt cả ba lượt, trần poll khoảng 2.500 lượt mỗi giây. Từ 24/12/2026 người ở xa poll mỗi 60 giây thay vì 10 giây; nhờ vậy 50.000 người chờ không gây lỗi nào, chỉ có p95 poll trong 30 giây đầu là 0,49 giây, trên mốc 0,2 giây. Mốc 100.000 chưa đạt.

**Cách hiểu con số.** "30.000 người đồng thời" nghĩa là 30.000 người cùng vào trang lúc mở bán, phần lớn đang chờ trong hàng chờ ảo. Con số này không có nghĩa là 30.000 request ghi mỗi giây, vì hàng chờ ảo chỉ cho một số người cố định mỗi giây đi vào luồng giữ ghế.

---

## 1. Kết luận

- **Không cần đổi kiến trúc.** Một app FastAPI, một Postgres và một Redis vẫn đủ cho 30.000 người, nếu thêm vài lớp phía trước và cấu hình lại kết nối.
- **Hàng chờ ảo (Phase F) đã giữ tải ghi ở mức cố định.** Luồng giữ ghế và tạo đơn chỉ nhận `queue_admit_per_second` người mỗi giây, bất kể bao nhiêu người đang chờ. Vì vậy phần khó scale nhất, tức khoá ghế trên Postgres, không phải là nút thắt.
- **Nút thắt thật nằm trước cổng hàng chờ:** poll vị trí, xem trang show và sơ đồ ghế, đăng nhập. Tải của các luồng này tăng theo số người chờ. Từ [6.3](roadmap.md#63-poll-hàng-chờ-không-đọc-postgres), lượt poll không còn đọc Postgres.

## 2. Tải ước tính khi 30.000 người vào lúc mở bán

| Luồng | Ai gọi, bao lâu một lần | Ước tính | Hiện tại chạm vào đâu |
| --- | --- | --- | --- |
| Poll vị trí hàng chờ (`GET /queue/{token}`) | Mọi người đang chờ, mỗi 1–10 giây (`_clamp_ms`; từ 23/12/2026 là 1–60 giây, tức khoảng 700 req/s, tối đa 1.500 ở phút mở bán) | 3.000–30.000 req/s | Mỗi lần gồm 2 query Postgres (`users`, `shows`) và 1 script Lua trên Redis. Tổng cộng **6.000–60.000 query/s vào Postgres** |
| Trang show, sơ đồ ghế | Mọi người, tải lại liên tục quanh giờ mở bán | Vài nghìn req/s | Cache Redis 2 giây (`cache_ttl_seconds`), và Cloudflare giữ thêm 2 giây ([4.5](roadmap.md#45-cache-dữ-liệu-công-khai-ở-cdn)) |
| Đăng nhập | Token sống 1 giờ (`jwt_expires_seconds`), nên phần lớn khách đăng nhập trong vài phút trước giờ mở bán | 30–250 lần/s | argon2 tốn khoảng 19 ms CPU và **64 MiB RAM** mỗi lần (đo trên máy dev) |
| Giữ ghế, tạo đơn | Chỉ người đã được cho vào | `queue_admit_per_second` (mặc định 20) người/s × vài request, tức dưới 100 req/s | Postgres: khoá ghế theo thứ tự, advisory lock theo cặp (khách, show) |
| Webhook SePay | Một lần cho mỗi đơn | Vài chục req/s lúc cao điểm | Postgres, khoá dòng đơn hàng |
| Đối soát | Worker, mỗi 60 giây | 1 lần gọi API SePay mỗi phút | API SePay (giới hạn 2 lần/giây), không phân trang |

## 3. Nút thắt và hướng xử lý

Các mục đánh số S1–S9 để không trùng với số thứ tự trong [scenarios.md](scenarios.md).

| # | Vấn đề | Code hiện tại | Hướng xử lý |
| --- | --- | --- | --- |
| S1 | **Poll hàng chờ đọc Postgres.** Đây là tải lớn nhất và tăng theo số người chờ | `queue_status` dùng `require_role`, hàm này gọi `session.get(User)` (`app/auth/security.py`). Sau đó còn gọi `_published_show` (`app/queue/router.py`) | Xác thực lượt poll chỉ bằng chữ ký: access token và queue token đều là JWT, và queue token đã chứa `sub` và `show`. Cache thông tin show mà hàng chờ cần (`sale_starts_at`, `queue_enabled`) trong RAM mỗi process khoảng 5 giây. Khi đó mỗi lần poll chỉ còn đúng 1 lệnh Redis. Đánh đổi: người dùng vừa bị khoá vẫn poll được tới khi token hết hạn, nhưng vẫn bị chặn ở bước giữ ghế. Cùng hướng với mục 6.1 của thiết kế tham khảo. **Đã làm ở [6.3](roadmap.md#63-poll-hàng-chờ-không-đọc-postgres)**, với cache theo `CACHE_TTL_SECONDS` (2 giây) |
| S2 | **Pool kết nối Postgres để mặc định** | `create_async_engine(..., pool_pre_ping=True)` trong `app/db.py` cho mỗi process 5 kết nối và 10 kết nối dự phòng, chờ tối đa 30 giây mới báo lỗi. 8 instance × 4 worker × 15 = 480 kết nối, vượt `max_connections = 100` mặc định của Postgres | Đặt PgBouncer ở transaction mode giữa app và Postgres. Cấu hình pool rõ ràng (xem dưới bảng), với `pool_timeout` 2–3 giây để trả 503 nhanh thay vì dồn request. Advisory lock đang dùng `pg_advisory_xact_lock` (theo transaction), nên chạy đúng qua PgBouncer transaction mode |
| S3 | **Redis lỗi lúc mở bán** | Hàng chờ trả 503 (`app/errors.py`), nên không ai được cho vào thêm và đợt bán dừng lại. Người đã có admission token vẫn mua tiếp, vì token là JWT. Cache và các giới hạn tần suất (giữ ghế, đăng nhập, đăng ký, quên mật khẩu) thì bỏ qua Redis (fail-open), nên **mọi lượt xem danh sách show và trang sự kiện dồn thẳng vào Postgres**. Sơ đồ ghế đỡ hơn: các request tới cùng lúc trong một process dùng chung một lần tính (`cached` trong `app/db.py`), nhưng tính xong lại phải tính tiếp vì không còn cache | Dùng Redis có replica và Sentinel, hoặc Redis managed. CDN (S5) che phần đọc trong lúc Redis lỗi |
| S4 | **Tốc độ cho vào cố định, hết vé không báo** | `queue_admit_per_second = 20`, nên 30.000 người cần khoảng 25 phút để vào hết. Đây là cấu hình lúc khởi động, không đổi được giữa đợt bán. Hàng chờ chưa biết khi nào show hết ghế | Đặt tốc độ cho vào theo năng lực đo được của luồng giữ ghế (mục 6). Khi show hết ghế, trả trạng thái "hết vé" cho cả hàng chờ để mọi người ngừng poll |
| S5 | **Mọi request đọc đều đi tới app** | Danh sách show, trang sự kiện và sơ đồ ghế được cache trên Redis 2 giây | Đặt CDN (ví dụ Cloudflare) trước app. Trả `Cache-Control: public, max-age=2` cho các GET công khai, để CDN trả phần lớn request mà không tới app. Dùng luôn WAF và giới hạn theo IP của CDN. **Đã làm** ở [4.5](roadmap.md#45-cache-dữ-liệu-công-khai-ở-cdn): trên staging, 716 lượt xem một trang trong 8 giây chỉ sinh 5 request tới máy chủ. nginx cũng giới hạn số trang công khai mỗi địa chỉ mở được ([4.3](roadmap.md#43-nginx)) |
| S6 | **Đăng nhập dồn sát giờ mở bán** | argon2 dùng cấu hình mặc định (64 MiB, ~19 ms) và chạy trong threadpool, nên không chặn event loop. Mỗi process chỉ băm tối đa 4 mật khẩu cùng lúc (`in_hash_thread`), tức khoảng 256 MiB, thay vì 40 luồng × 64 MiB ≈ 2,5 GB; các lượt còn lại xếp hàng. `login` trả kết nối DB về pool trước khi băm. Đã giới hạn số lần đăng nhập **sai** theo tài khoản và IP (#8), nhưng lần đăng nhập đúng không bị đếm, nên đỉnh tải lúc mở bán không giảm. Hơn 100 lượt đăng nhập từ một IP được xử lý cùng lúc thì một số lượt nhận 429 | Thêm refresh token hoặc phiên dài hơn, để khách đăng nhập từ trước. Tính RAM cho đỉnh đăng nhập khi chọn cỡ máy. Khi đặt app sau CDN và nginx, cấu hình để app nhận đúng IP của khách (`FORWARDED_ALLOW_IPS` của uvicorn), nếu không mọi khách bị tính chung một IP |
| S7 | **Bot chiếm chỗ** (#83) | Mỗi tài khoản giữ tối đa 8 vé và 10 lần giữ ghế mỗi phút; giữ trọn 3 lượt trong một giờ mà không trả tiền thì phải chờ 15 phút. Mỗi IP đăng ký tối đa 30 tài khoản mỗi giờ. Dùng nhiều tài khoản qua nhiều IP vẫn lách được | Dùng Turnstile hoặc CAPTCHA khi vào hàng chờ, và giới hạn theo IP ở CDN |
| S8 | **Không chạy được nhiều instance** | Poster lưu trên đĩa của từng máy (#42). Starlette nhận toàn bộ body trước khi code kiểm tra giới hạn 5 MB (#43) | Lưu poster lên S3 hoặc R2. Giới hạn kích thước body ở nginx (`client_max_body_size 6m`). **Đã làm** ở [3.1](roadmap.md#31-poster-lên-cloudflare-r2) và [4.3](roadmap.md#43-nginx): hai bản API chạy sau nginx, poster nằm trên object storage |
| S9 | **Phụ thuộc bên ngoài không theo kịp** | Ảnh QR lấy từ vietqr.app cho mỗi đơn (#94). Đối soát không phân trang (#128). Email gửi qua một máy chủ SMTP | Tự sinh QR (đã làm, `payment.qr_content`). Phân trang khi gọi API SePay. Chạy từ 2 worker trở lên (đã an toàn nhờ `SKIP LOCKED`) và dùng dịch vụ email có throughput cao |

Cấu hình pool gợi ý cho S2. Các con số là điểm xuất phát, phải chỉnh theo kết quả đo:

```python
engine = create_async_engine(
    settings.database_url,
    pool_size=10,
    max_overflow=5,
    pool_timeout=3,  # hết kết nối thì báo lỗi sau 3 giây, không dồn request tới 30 giây
    pool_pre_ping=True,
)
```

Khi đi qua PgBouncer ở transaction mode, asyncpg không được dùng lại prepared statement giữa các kết nối server. Có hai cách:
- Tắt cache prepared statement của cả asyncpg lẫn SQLAlchemy, và đặt tên prepared statement ngẫu nhiên. Xem mục "Prepared Statement Name with PGBouncer" trong tài liệu dialect asyncpg của SQLAlchemy.
- Hoặc dùng PgBouncer 1.21 trở lên, với `max_prepared_statements`.

Tổng `instance × worker × (pool_size + max_overflow)` phải nhỏ hơn giới hạn client của PgBouncer. Số kết nối thật tới Postgres do `default_pool_size` của PgBouncer quyết định.

## 4. Hạ tầng đích

```mermaid
flowchart LR
    client[Trình duyệt, app] --> cdn["CDN + WAF<br/>cache GET công khai, Turnstile, giới hạn theo IP"]
    cdn --> lb[nginx / load balancer]
    sepay[Webhook SePay] --> lb
    lb --> app["App × N<br/>gunicorn + uvicorn workers"]
    app --> pgb[PgBouncer]
    worker["Worker × 2<br/>outbox, đối soát"] --> pgb
    pgb --> pg[(Postgres primary)]
    pgb --> replica[(Postgres replica)]
    pg -. replication .-> replica
    app --> redis[("Redis primary + replica<br/>Sentinel")]
    app --> s3[(S3 / R2: poster)]
```

| Thành phần | Điểm xuất phát cho bài đo (chưa phải kết luận) |
| --- | --- |
| App | 4–8 instance, mỗi instance 4 vCPU, số worker bằng số vCPU. Tính thêm RAM cho đỉnh đăng nhập (S6) |
| PgBouncer | Transaction mode, đặt cạnh Postgres |
| Postgres | Primary 8 vCPU, 32 GB RAM, cộng 1 read replica. Replica chỉ phục vụ phần catalog. Màn hình đơn hàng và vé của chính khách vẫn đọc từ primary, giống thiết kế tham khảo |
| Redis | Primary và replica, có Sentinel, khoảng 2 vCPU, 4 GB RAM |
| Worker | 2 instance |

**Vận hành một đợt mở bán:**
- **Khoảng 30 phút trước giờ mở bán:**
  - Scale out app. Autoscaling phản ứng theo phút, trong khi đỉnh tải tới trong vài giây.
  - Kiểm tra Redis replica và PgBouncer.
  - Bật hàng chờ cho show.
- **Trong lúc bán:**
  - Theo dõi p95 từng endpoint, thời gian chờ pool kết nối, độ trễ Redis, độ dài hàng chờ và tỉ lệ 409 `SEAT_UNAVAILABLE`.
  - Nếu p95 của `POST /holds` vượt mục tiêu thì giảm tốc độ cho vào cho các đợt bán sau (S4).
- **Sau khi bán:** scale in.

Cần thêm giám sát (#140): Prometheus và Grafana cho số liệu, OpenTelemetry để trace request qua app, Postgres và Redis, cùng cảnh báo khi email tồn đọng. Cảnh báo khi worker ngừng đã có (#143).

## 5. Những thứ chưa cần

| Không làm | Vì sao |
| --- | --- |
| Microservices, Kafka hay RabbitMQ cho luồng đặt vé | Hàng chờ ảo đã điều tiết tải ghi. Outbox và worker với `SKIP LOCKED` đủ cho phát vé và gửi email |
| Shard Postgres theo `show_id`, kiến trúc cell | Chỉ cần ở quy mô 300.000 người trở lên (mục 7.1 của thiết kế tham khảo) |
| Kubernetes | Tiện cho autoscale nhưng không bắt buộc. Vài máy ảo chạy Docker sau load balancer vẫn đủ |
| Đổi cách khoá ghế | Tranh chấp chỉ xảy ra khi nhiều người chọn cùng một ghế, và đó đúng là nghiệp vụ. Khoá theo thứ tự đã chống deadlock |

## 6. Lộ trình

| Bước | Việc | Xong khi |
| --- | --- | --- |
| 1 | Viết kịch bản k6 cho đợt mở bán: vào hàng chờ, poll, xem sơ đồ ghế, giữ ghế, tạo đơn, webhook giả lập. Thêm số liệu Prometheus | Có số đo thật cho mốc 1.000 người và đã điền bảng Evidence trong README |
| 2 | S1 và S2: poll không đọc Postgres, cấu hình pool, thêm PgBouncer | Poll không sinh query Postgres nào. Không còn lỗi hết kết nối ở 10.000 người |
| 3 | S5, S6, S7: CDN, refresh token hoặc phiên dài hơn, Turnstile | Phần lớn GET công khai được trả từ CDN (đo cache hit ratio) |
| 4 | S3: Redis có replica và Sentinel | Tắt Redis primary giữa bài đo, đợt bán chạy tiếp sau vài giây |
| 5 | S8 và S9, Dockerfile, CI, chạy nhiều instance, read replica | 4 instance trở lên chạy sau load balancer, poster đọc được từ mọi instance |
| 6 | S4: đo ở 30.000 người, chọn tốc độ cho vào, báo hết vé | p95 của `POST /holds` dưới 500 ms ở tốc độ cho vào đã chọn |

Bước 2 cho hiệu quả lớn nhất so với lượng code phải viết, nhưng phải làm sau bước 1 để có số đo trước và sau khi sửa.

Khi tải vượt xa 30.000 người, xem mục 6 và 7 của [thiết kế tham khảo](reference-design-cticket.vi.md): đưa phòng chờ ra edge, kiến trúc cell, shard Postgres, đăng ký trước rồi bốc thăm.
