# Lộ trình đưa EventHub lên production

> Viết ngày 13/12/2026, dựa trên code tại commit `6e466aa`. Làm xong bước nào thì tick bước đó trong [bảng theo dõi](#bảng-theo-dõi) và cập nhật tài liệu liên quan trong cùng commit.
>
> Nếu giao cho Claude Code: dùng skill `superpowers:executing-plans`, làm từng bước theo đúng thứ tự, dừng lại ở mỗi **Cổng** để bạn kiểm tra.

**Đích đến.** Làm xong mọi bước 🔴 thì EventHub bán được vé thật và nhận tiền thật, cho đợt mở bán khoảng 1.000 người cùng lúc, trên một máy chủ, có sao lưu, giám sát và quy trình deploy. Giai đoạn 8 đưa hệ thống lên 10.000–30.000 người, và chỉ làm khi số đo cho thấy cần.

**Phạm vi.** Repo này gồm API (`app/`) và trang web (`web/`) cho khách, nhà tổ chức, người soát vé và admin. Hai phần được test và deploy cùng nhau, từ cùng một commit.

**Tài liệu liên quan:** [requirements.md](requirements.md) (các mã US-xx), [scenarios.md](scenarios.md) (các mã #số), [scaling.md](scaling.md) (các mã S1–S9), [flows.md](flows.md), [data-model.md](data-model.md), [api.md](api.md).

## Mục lục

- [Cách đọc](#cách-đọc)
- [Các bẫy đã xác nhận bằng chạy thử](#các-bẫy-đã-xác-nhận-bằng-chạy-thử)
- [Quyết định kỹ thuật](#quyết-định-kỹ-thuật)
- [Quy tắc áp dụng cho mọi bước](#quy-tắc-áp-dụng-cho-mọi-bước)
- [Bảng theo dõi](#bảng-theo-dõi)
- [Chi phí hằng tháng](#chi-phí-hằng-tháng)
- [Giai đoạn 0: Chuẩn bị](#giai-đoạn-0-chuẩn-bị)
- [Giai đoạn 1: Sửa lỗi đã xác nhận](#giai-đoạn-1-sửa-lỗi-đã-xác-nhận)
- [Giai đoạn 2: Docker, CI, README](#giai-đoạn-2-docker-ci-readme)
- [Giai đoạn 3: Tính năng còn thiếu](#giai-đoạn-3-tính-năng-còn-thiếu)
- [Giai đoạn 4: Hạ tầng và deploy](#giai-đoạn-4-hạ-tầng-và-deploy)
- [Giai đoạn 5: Theo dõi hệ thống](#giai-đoạn-5-theo-dõi-hệ-thống)
- [Giai đoạn 6: Đo tải và tối ưu](#giai-đoạn-6-đo-tải-và-tối-ưu)
- [Giai đoạn 7: Ra mắt](#giai-đoạn-7-ra-mắt)
- [Giai đoạn 8: Mở rộng lên 10.000–30.000 người](#giai-đoạn-8-mở-rộng-lên-1000030000-người)
- [Phụ lục A: Đối chiếu với các tài liệu cũ](#phụ-lục-a-đối-chiếu-với-các-tài-liệu-cũ)
- [Phụ lục B: Biến môi trường](#phụ-lục-b-biến-môi-trường)
- [Phụ lục C: File cấu hình đầy đủ](#phụ-lục-c-file-cấu-hình-đầy-đủ)
- [Phụ lục D: Sổ tay xử lý sự cố](#phụ-lục-d-sổ-tay-xử-lý-sự-cố)
- [Phụ lục E: Những thứ cố ý không làm](#phụ-lục-e-những-thứ-cố-ý-không-làm)
- [Phụ lục F: Nguồn và mức độ kiểm chứng](#phụ-lục-f-nguồn-và-mức-độ-kiểm-chứng)

## Cách đọc

Mỗi bước có cùng một khuôn:

- **Vì sao:** vấn đề là gì, có số đo nếu đã đo.
- **Cần có:** tài khoản, bước trước, hoặc biến môi trường phải sẵn sàng.
- **Cách làm:** việc phải làm, theo thứ tự.
- **Kiểm tra:** lệnh chạy và kết quả mong đợi.
- **Đạt khi:** điều kiện để tick bước đó.

| Ký hiệu | Nghĩa |
| --- | --- |
| 🔴 | Phải xong trước khi nhận tiền thật |
| 🟡 | Phải xong trước sự kiện lớn đầu tiên. Bán thử vài chục vé thì chưa cần |
| ⚪ | Chỉ làm khi số đo cho thấy cần |
| 🧪 | Cách làm đã được viết thử và chạy trong một bản clone tạm ngày 13/12/2026. Bước không có ký hiệu này là thiết kế, chưa chạy |
| `<domain>` | Tên miền của bạn. File mẫu dùng `example.com` |

Xem [Phụ lục F](#phụ-lục-f-nguồn-và-mức-độ-kiểm-chứng) để biết chính xác phần nào đã chạy và phần nào chưa.

## Các bẫy đã xác nhận bằng chạy thử

Đây là những chỗ hệ thống hỏng thật khi chạy thử, chứ không phải suy đoán. Máy thử là MacBook M4 Pro, nên con số trên VPS sẽ khác.

| Bẫy | Kết quả đo được | Xử lý ở |
| --- | --- | --- |
| Một lần chuyển tiền bị tính hai lần, nếu webhook và API của SePay dùng ID khác nhau | Khách chuyển 1.250.000đ, đơn 2.500.000đ thành `PAID` | [1.1](#11-một-lần-chuyển-tiền-chỉ-được-tính-một-lần) |
| Băm mật khẩu tốn 64 MB mỗi lần và chạy tới 40 lần cùng lúc | 60 request đăng nhập từ **một** IP làm sập cả hai container API (giới hạn 768 MB, không swap) | [1.3](#13-đăng-nhập-dồn-không-làm-sập-máy-chủ) |
| Máy chủ mail chậm làm kẹt mọi việc khác của worker | 8 email × 0,5 giây làm ghế hết hạn nhả trễ 4,2 giây | [1.4](#14-worker-mỗi-việc-một-vòng-lặp) |
| Một giao dịch hỏng chặn cả lượt đối soát | 3 lượt chạy đều dừng, ghế của cả 3 đơn quá hạn vẫn bị giữ | [1.2](#12-đối-soát-qua-api-v2-không-bỏ-sót-không-kẹt) |
| Poll hàng chờ đọc Postgres hai lần | Tải tăng tới 6.000 lượt/giây: p95 2,28 giây và 3,26% lỗi. Sau khi sửa: 2,28 **ms** và 0 lỗi | [6.3](#63-poll-hàng-chờ-không-đọc-postgres) |
| `docker compose up -d` thay cả hai bản API cùng lúc | 343 trên 4.000 request bị 502. Thay lần lượt từng bản: 0 trên 8.000 | [4.6](#46-deploy-tự-động-và-quay-lui) |
| Python chạy làm tiến trình số 1 trong container không nghe tín hiệu dừng | Worker mất 10,2 giây rồi bị giết. Có `init: true`: 0,1 giây | [4.2](#42-compose-cho-production) |
| File compose production trùng `name` với cụm dev | Chạy trên máy dev sẽ thay mất container Postgres và Redis đang có | [4.2](#42-compose-cho-production) |
| Sentry SDK 3 không báo lỗi ghi bằng `log.exception`, và mặc định gửi biến cục bộ cùng IP của khách | Lỗi của worker không được báo; mật khẩu có thể nằm trong báo cáo lỗi | [5.2](#52-sentry-báo-lỗi-mà-không-lộ-dữ-liệu-khách) |
| App kết nối Postgres bằng user superuser | User đó chạy được lệnh shell trên máy chủ DB và đọc được file bất kỳ. Một lỗ hổng SQL là mất cả máy | [4.2](#42-compose-cho-production) |
| `.gitignore` chỉ bỏ qua `.env`, không bỏ qua `.env.postgres` | Dễ commit nhầm mật khẩu lên repo công khai | [2.3](#23-bảo-vệ-repo) |

Hai bẫy khác lấy từ tài liệu chính thức của Cloudflare, chưa tự kiểm chứng được:

- Phản hồi 404 không có `Cache-Control` bị Cloudflare giữ 3 phút. Sự kiện vừa được duyệt sẽ vẫn báo "không tìm thấy" ([4.5](#45-cache-dữ-liệu-công-khai-ở-cdn)).
- Bot Fight Mode có thể chặn webhook, và gói Free không có cách nào miễn trừ bằng luật WAF ([4.4](#44-cloudflare-tunnel-access-waf)).

## Quyết định kỹ thuật

| Chọn | Thay vì | Lý do |
| --- | --- | --- |
| Một VPS chạy Docker Compose | Kubernetes, dịch vụ quản lý sẵn | Đúng phạm vi README. Bài đo 1.000 người dùng chưa tới 1 nhân CPU cho mỗi thành phần |
| Cloudflare Tunnel, rồi tới nginx | Mở cổng 443 và tự lo chứng chỉ | Máy chủ không mở cổng web nào, nên không ai đi vòng qua Cloudflare được. Không phải gia hạn chứng chỉ, không vướng việc Docker tự mở cổng vượt qua `ufw` |
| Bốn container API (`api_a` tới `api_d`), mỗi cái một process | `uvicorn --workers N` | Deploy thay từng cái nên không rớt request. Số liệu của mỗi process tách riêng |
| Upload poster qua API rồi đẩy lên R2 | Link upload trực tiếp từ trình duyệt | Giữ nguyên API và phần kiểm tra nội dung ảnh. Link ký sẵn của R2 không giới hạn được dung lượng file |
| Resend qua SMTP | Resend qua HTTP API | `app/mailer.py` đã nói SMTP, nên chỉ đổi cấu hình. SMTP của Resend vẫn hỗ trợ khoá chống gửi trùng |
| JWT 7 ngày, thu hồi bằng cột `tokens_valid_after` | Access token ngắn hạn cộng refresh token | App đã đọc user từ DB ở mỗi request, nên kiểm tra thêm một cột là miễn phí, và thu hồi có hiệu lực ngay. Không cần thêm bảng hay logic xoay token |
| Cloudflare Turnstile | reCAPTCHA | Miễn phí không giới hạn lượt, ít làm phiền khách |
| pgBackRest ghi liên tục lên R2 | `pg_dump` mỗi ngày | Mất tối đa khoảng 1 phút dữ liệu thay vì 24 giờ. Với vé và tiền, mất một ngày là không chấp nhận được |
| Sentry và Grafana Cloud | Tự chạy Prometheus, Grafana, Loki | Gói miễn phí đủ dùng. Hệ thống giám sát không được chết cùng máy chủ mà nó giám sát |
| Không tách tầng service trong code | Chia lại thư mục | Code hiện tại đọc được. Chỉ tách file mới khi có trách nhiệm mới (`storage.py`, `captcha.py`, `observability.py`) |

Sơ đồ hệ thống khi ra mắt:

```mermaid
flowchart LR
    user["Trình duyệt, app soát vé"] --> cf["Cloudflare<br/>DNS, WAF, cache, Turnstile"]
    sepay[SePay] -->|webhook| cf
    admin[Admin] -->|đăng nhập Access| cf
    cf -->|"Tunnel, không mở cổng"| tunnel[cloudflared]
    subgraph vps ["Một VPS, Docker Compose"]
        tunnel --> nginx
        nginx --> a["api_a, api_b"]
        nginx --> b["api_c, api_d"]
        a & b --> pg[(PostgreSQL 18)]
        a & b --> redis[(Redis 8)]
        worker --> pg
        worker --> redis
        alloy[Alloy]
    end
    a & b -->|poster| r2[("R2: ảnh")]
    cf -->|media.domain| r2
    worker -->|email| resend[Resend]
    worker -->|đối soát| sepay
    pg -->|sao lưu liên tục| backup[("R2: backup")]
    alloy -->|"số liệu, log"| grafana[Grafana Cloud]
    a & b & worker -->|lỗi| sentry[Sentry]
```

## Quy tắc áp dụng cho mọi bước

- **Nhánh:** làm trên `dev`. Lên `main` bằng pull request, sau khi CI xanh.
- **Commit:** tiền tố `feat:`, `fix:`, `docs:`, `test:`, `chore:`. Mỗi bước một hoặc vài commit, mỗi commit đều chạy được.
- **Test trước:** viết test, chạy để thấy nó **trượt** đúng lý do, rồi mới sửa code. Test đạt ngay từ đầu thì không chứng minh được gì.
- **Trước khi commit:** `uv run ruff check . && uv run ruff format --check . && uv run pytest -q`.
- **Coverage:** không thấp hơn 90% (97% ngày 24/12/2026).
- **Migration:** `uv run alembic check` phải báo không lệch. Chỉ thêm, chưa xoá (xem [4.7](#47-migration-không-gây-gián-đoạn)).
- **Tài liệu:** đổi hành vi thì sửa `api.md`, `flows.md`, `data-model.md`, và đổi ⚠️ thành ✅ trong `scenarios.md`, ngay trong commit đó.
- **Bí mật:** không bao giờ vào git, log, hay báo cáo lỗi. Repo này công khai.

## Bảng theo dõi

Số ngày là ước lượng thô cho một người làm toàn thời gian, chưa tính thời gian chờ (xác minh tên miền, hợp đồng, luật sư).

**Giai đoạn 0: Chuẩn bị** (1 ngày)
- [ ] [0.1](#01-tài-khoản-dịch-vụ) Tài khoản dịch vụ 🔴 · đang dùng Cloudflare, Resend, SePay và Sentry; còn VPS, Grafana Cloud, và thử vào lại Cloudflare bằng mã khôi phục
- [ ] [0.2](#02-tên-miền-và-ba-môi-trường) Tên miền và ba môi trường 🔴 · DNS đã ở Cloudflare, dev và staging đang chạy; còn production
- [ ] [0.3](#03-nơi-cất-bí-mật) Nơi cất bí mật 🔴 · lịch sử git sạch; còn soát lại từng bí mật của staging đã có trong trình quản lý mật khẩu chưa

**Giai đoạn 1: Sửa lỗi đã xác nhận** (4,5 ngày)
- [x] [1.1](#11-một-lần-chuyển-tiền-chỉ-được-tính-một-lần) Một lần chuyển tiền chỉ được tính một lần 🔴 🧪
- [x] [1.2](#12-đối-soát-qua-api-v2-không-bỏ-sót-không-kẹt) Đối soát qua API v2, không bỏ sót, không kẹt 🔴 🧪
- [x] [1.3](#13-đăng-nhập-dồn-không-làm-sập-máy-chủ) Đăng nhập dồn không làm sập máy chủ 🔴 🧪
- [x] [1.4](#14-worker-mỗi-việc-một-vòng-lặp) Worker: mỗi việc một vòng lặp 🔴 🧪
- [x] [1.5](#15-gửi-mail-an-toàn) Gửi mail an toàn 🔴 🧪
- [x] [1.6](#16-production-không-khởi-động-khi-thiếu-cấu-hình) Production không khởi động khi thiếu cấu hình 🔴 🧪
- [x] [1.7](#17-quá-tải-trả-503-dữ-liệu-xấu-trả-4xx) Quá tải trả 503, dữ liệu xấu trả 4xx 🔴 🧪
- [x] [1.8](#18-nhật-ký-thao-tác-của-admin) Nhật ký thao tác của admin 🔴 🧪
- [x] [1.9](#19-redis-sập-không-kéo-cả-app-xuống) Redis sập không kéo cả app xuống 🔴 🧪
- [x] [1.10](#110-dùng-lại-idempotency-key-cho-yêu-cầu-khác-phải-báo-lỗi) Dùng lại Idempotency-Key cho yêu cầu khác phải báo lỗi 🔴 🧪
- [x] [1.11](#111-không-thêm-hay-xoá-show-khi-sự-kiện-đang-được-gửi-duyệt) Không thêm hay xoá show khi sự kiện đang được gửi duyệt 🟡 🧪
- [x] [1.12](#112-cổng-dev-chỉ-mở-trên-máy-mình) Cổng dev chỉ mở trên máy mình 🔴

**Giai đoạn 2: Docker, CI, README** (2 ngày)
- [x] [2.1](#21-dockerfile) Dockerfile 🔴 🧪
- [x] [2.2](#22-ci) CI 🔴 · hai job xanh dưới 5 phút; một test hỏng làm CI đỏ và chặn gộp vào `main`
- [x] [2.3](#23-bảo-vệ-repo) Bảo vệ repo 🔴 · ruleset cho `main`, Dependabot alerts, CodeQL và environment `production` đã bật ngày 24/12/2026
- [x] [2.4](#24-readme) README 🔴 · RPO và RTO cập nhật sau 4.8

**Giai đoạn 3: Tính năng còn thiếu** (18 ngày, riêng 🔴 khoảng 10 ngày)
- [x] [3.1](#31-poster-lên-cloudflare-r2) Poster lên Cloudflare R2 🔴
- [x] [3.2](#32-email-tiếng-việt-qua-outbox-và-resend) Email tiếng Việt qua outbox và Resend 🔴 · mọi mục kiểm tra đã đạt, gồm thư bị trả về ở staging; từ 02/01/2027 xem báo cáo DMARC rồi đổi `p=none` thành `p=quarantine`; còn hộp thư `SUPPORT_EMAIL`, thiếu nó thì production không khởi động
- [x] [3.3](#33-xác-minh-email) Xác minh email 🔴
- [ ] [3.4](#34-captcha-khi-đăng-ký) CAPTCHA khi đăng ký 🔴 · code và test xong, widget Turnstile của staging đã tạo, đăng ký không có token nhận 403; trang đăng ký có widget, `TURNSTILE_SITE_KEY` của staging đã đặt; còn tên miền trang web ở staging, rồi đăng ký thật
- [x] [3.5](#35-phiên-đăng-nhập-dài-và-thu-hồi-được) Phiên đăng nhập dài và thu hồi được 🔴 🧪
- [ ] [3.6](#36-điều-khoản-và-đồng-ý-xử-lý-dữ-liệu) Điều khoản và đồng ý xử lý dữ liệu 🔴 · code, test và ô đồng ý ở trang đăng ký xong; còn nội dung điều khoản do luật sư soạn
- [x] [3.7](#37-khách-tự-huỷ-đơn-chưa-trả-tiền) Khách tự huỷ đơn chưa trả tiền 🟡 🧪
- [ ] [3.8](#38-báo-khách-khi-tiền-có-vấn-đề) Báo khách khi tiền có vấn đề 🔴 · đã gửi email báo tiền cần trả và báo đã hoàn; còn phần lưu số tài khoản, chờ hỏi luật
- [ ] [3.9](#39-công-cụ-hỗ-trợ-khách-cho-admin) Công cụ hỗ trợ khách cho admin 🔴 · code và test xong; còn diễn thử với người đóng vai khách
- [x] [3.10](#310-cors-và-openapi-cho-frontend) CORS và OpenAPI cho frontend 🔴 · trang web nằm trong repo (`web/`); CI so kiểu dữ liệu của nó với API và chạy test trình duyệt trên cụm production; mua vé trọn luồng ở staging đạt ngày 25/12/2026
- [ ] [3.11](#311-tài-khoản-soát-vé) Tài khoản soát vé 🟡 · code và test xong; còn thử hai điện thoại ở staging
- [x] [3.12](#312-huỷ-show-và-đổi-giờ-diễn) Huỷ show và đổi giờ diễn 🟡 · huỷ 10.000 đơn trên staging mất 0,33 giây
- [x] [3.13](#313-tự-sinh-qr-chuyển-khoản) Tự sinh QR chuyển khoản 🟡
- [x] [3.14](#314-các-luật-nghiệp-vụ-nhỏ) Các luật nghiệp vụ nhỏ 🟡
- [x] [3.15](#315-khoá-ghế-không-bán-và-vé-mời) Khoá ghế không bán và vé mời 🟡

**Giai đoạn 4: Hạ tầng và deploy** (6 ngày)
- [ ] [4.1](#41-máy-chủ) Máy chủ 🔴 · staging chạy trên máy ở nhà, cạnh Coolify: user `deploy`, sysctl, tự chạy lại sau khi khởi động lại máy; còn tường lửa, và VPS cho production
- [ ] [4.2](#42-compose-cho-production) Compose cho production 🔴 · staging đạt cả 7 mục kiểm tra, tự chạy lại sau khi khởi động lại máy; còn production, gồm cả tunnel, Access và thêm tên miền của nó vào các luật ở 4.4 và 4.5
- [x] [4.3](#43-nginx) nginx 🔴 🧪 · đường dẫn nội bộ, 413, gzip và IP thật của điện thoại dùng 4G đều đúng ở staging
- [x] [4.4](#44-cloudflare-tunnel-access-waf) Cloudflare: Tunnel, Access, WAF 🔴 · cả sáu bước đều chạy đúng ở staging
- [x] [4.5](#45-cache-dữ-liệu-công-khai-ở-cdn) Cache dữ liệu công khai ở CDN 🔴 · chạy đúng ở staging: 716 lượt xem một trang trong 8 giây, 5 request tới máy chủ
- [x] [4.6](#46-deploy-tự-động-và-quay-lui) Deploy tự động và quay lui 🔴 · merge vào `main` thì staging chạy bản mới sau gần 5 phút, 0 request lỗi; bản cố ý hỏng tự về bản cũ; quay lui mất khoảng một phút; `production` đã có người duyệt, còn chờ máy chủ và secret
- [x] [4.7](#47-migration-không-gây-gián-đoạn) Migration không gây gián đoạn 🔴 · quy tắc ở `data-model.md` mục 8, mọi migration bỏ cuộc sau 3 giây chờ khoá, đã thử trên máy dev; thêm index ở staging trong lúc k6 chạy: p95 không đổi
- [ ] [4.8](#48-sao-lưu-và-khôi-phục) Sao lưu và khôi phục 🔴 🧪 · đã diễn tập trên máy dev bằng file trong repo, với MinIO thay R2: sao lưu, xoá vé, khôi phục theo thời điểm, khớp số; staging sao lưu lên R2 mỗi đêm, đã xoá vé rồi khôi phục từ R2: khớp số, RTO 86 giây; còn dựng lại trên một VPS mới
- [x] [4.9](#49-xoay-khoá) Xoay khoá 🔴 · đã đổi khoá SePay và Resend ở staging trong chưa tới 10 phút, không gián đoạn

**Giai đoạn 5: Theo dõi hệ thống** (3 ngày)
- [x] [5.1](#51-log-có-cấu-trúc-và-mã-request) Log có cấu trúc và mã request 🔴 🧪 · đã thử ở staging
- [x] [5.2](#52-sentry-báo-lỗi-mà-không-lộ-dữ-liệu-khách) Sentry: báo lỗi mà không lộ dữ liệu khách 🔴 🧪 · báo cáo không có dữ liệu khách; email của một lỗi mới tới trong vòng 1 tới 2 phút
- [x] [5.3](#53-kiểm-tra-từ-bên-ngoài) Kiểm tra từ bên ngoài 🔴 · thử ở staging: API mất đường ra ngoài thì email tới sau khoảng 4 phút, worker ngừng thì sau khoảng 6 phút
- [ ] [5.4](#54-số-liệu-và-bảng-theo-dõi) Số liệu và bảng theo dõi 🟡 · code, test và file Alloy xong; còn Grafana Cloud, ba bảng theo dõi và chạy thử ở staging
- [ ] [5.5](#55-cảnh-báo) Cảnh báo 🔴 · bốn cảnh báo 🔴 đều đã kêu thật ở staging; còn theo dõi một tuần xem có dưới 3 cảnh báo không, và các cảnh báo 🟡 cần Grafana
- [ ] [5.6](#56-theo-dõi-việc-bán-vé) Theo dõi việc bán vé 🟡 · code và test xong, số liệu đúng sau bài k6 1.000 khách; còn đối chiếu một ngày với SePay ở staging

**Giai đoạn 6: Đo tải và tối ưu** (3 ngày)
- [x] [6.1](#61-kịch-bản-mở-bán-bằng-k6) Kịch bản mở bán bằng k6 🔴 🧪 · đã chạy trên staging với 1.000 khách, thêm kịch bản hàng chờ 100.000 người
- [x] [6.2](#62-đo-mốc-1000-khách-trên-staging) Đo mốc 1.000 khách trên staging 🔴 · đạt cả ba lần, 0 lỗi; 10.000 khách cùng lúc đạt cả ba lần trên 4 nhân thật, một lần trên 2 nhân (sát ngưỡng); 50.000 người chờ đạt, trừ p95 poll trong 30 giây đầu; 100.000 người chưa đạt; chạy lại bài này khi có VPS production
- [x] [6.3](#63-poll-hàng-chờ-không-đọc-postgres) Poll hàng chờ không đọc Postgres 🟡 🧪 · một process trả lời 2.072 lượt mỗi giây, trước khi sửa 872 (đo trên máy dev)
- [x] [6.4](#64-tách-trạng-thái-ghế-khỏi-sơ-đồ-ghế) Tách trạng thái ghế khỏi sơ đồ ghế 🟡 · trang chọn ghế tải sơ đồ một lần rồi chỉ hỏi trạng thái
- [ ] [6.5](#65-các-điểm-chưa-tối-ưu-còn-lại) Các điểm chưa tối ưu còn lại ⚪

**Giai đoạn 7: Ra mắt** (3 ngày, cộng thời gian chờ)
- [ ] [7.1](#71-kiểm-chứng-sepay-bằng-tiền-thật) Kiểm chứng SePay bằng tiền thật 🔴
- [ ] [7.2](#72-pháp-lý-và-kế-toán) Pháp lý và kế toán 🔴
- [ ] [7.3](#73-rà-soát-bảo-mật) Rà soát bảo mật 🔴 · phần làm được trong repo xong (quyền theo `{id}`, token, upload, thư viện, bí mật trong git); quét image trên máy dev: sạch, trừ alloy (chờ bản mới) và `gosu` (ngoại lệ: không gọi tới code lỗi); còn các ô phải làm trên production
- [ ] [7.4](#74-diễn-tập-sự-cố) Diễn tập sự cố 🔴 · tám dòng đầu đạt ở staging; còn dòng 9, dựng lại trên máy mới từ bản sao lưu
- [ ] [7.5](#75-bán-thử) Bán thử 🔴
- [ ] [7.6](#76-ngày-mở-bán-lớn) Ngày mở bán lớn 🔴

**Giai đoạn 8: 10.000–30.000 người** (11 ngày)
- [ ] [8.1](#81-tính-dung-lượng) Tính dung lượng ⚪
- [ ] [8.2](#82-nhiều-máy-chạy-app) Nhiều máy chạy app ⚪
- [ ] [8.3](#83-pgbouncer-và-postgres-riêng) PgBouncer và Postgres riêng ⚪ 🧪
- [ ] [8.4](#84-redis-dự-phòng) Redis dự phòng ⚪
- [ ] [8.5](#85-hàng-chờ-chỉnh-được-trong-lúc-bán) Hàng chờ chỉnh được trong lúc bán ⚪ · báo hết vé đã xong; còn đổi tốc độ theo từng show và CAPTCHA ở cửa hàng chờ
- [ ] [8.6](#86-đo-10000-rồi-30000) Đo 10.000 rồi 30.000 ⚪

**Đường ngắn nhất tới lúc bán được vé thật:** 0 → 1 → 2 → các bước 🔴 của 3 → 4 → 5.1, 5.2, 5.3, 5.5 → 6.1, 6.2 → 7. Khoảng 30 ngày làm việc, cộng thời gian chờ. Trong lúc đó, việc ở [7.2](#72-pháp-lý-và-kế-toán) phải chạy song song từ ngày đầu.

## Chi phí hằng tháng

Giá tra ngày 13/12/2026, hãy kiểm tra lại trước khi đăng ký. Nguồn ở [Phụ lục F](#phụ-lục-f-nguồn-và-mức-độ-kiểm-chứng).

| Khoản | Khi ra mắt | Ghi chú |
| --- | --- | --- |
| VPS production, 4 vCPU / 8 GB (đủ cho 1.000 khách; 10.000 khách cùng lúc nên có 4 nhân thật, xem [6.2](#62-đo-mốc-1000-khách-trên-staging)) | 48 USD (DigitalOcean) hoặc 49,49 EUR chưa VAT (Hetzner Singapore) | Nhà cung cấp trong nước cũng được, và giảm bớt vấn đề chuyển dữ liệu ra nước ngoài ([7.2](#72-pháp-lý-và-kế-toán)) |
| VPS staging, 2 vCPU / 4 GB | 24 USD hoặc 26,99 EUR | Tắt khi không dùng để tiết kiệm |
| Cloudflare (DNS, Tunnel, WAF, cache, Turnstile) | 0 | Gói Free: 10 luật cache, 5 luật WAF, 1 luật giới hạn tần suất |
| Cloudflare R2 | Khoảng 0 | Miễn phí 10 GB lưu trữ, 1 triệu lượt ghi, 10 triệu lượt đọc mỗi tháng, không tính phí tải ra |
| Resend | 20 USD | Gói Free chỉ 100 email mỗi ngày, không đủ cho một buổi mở bán. Gói Pro được 50.000 email mỗi tháng |
| SePay | Từ 120.000đ | Gói Free có 50 giao dịch mỗi tháng, vượt thì tính thêm. Chọn mức theo số đơn dự kiến |
| Sentry, Grafana Cloud | 0 | Gói miễn phí |
| GitHub | 0 | Repo công khai |
| **Tổng** | **Khoảng 100 USD mỗi tháng** | Chưa gồm tên miền, luật sư, kế toán |

---

## Giai đoạn 0: Chuẩn bị

Không viết code. Làm trước vì vài việc phải chờ: xác minh tên miền gửi mail có thể mất tới 72 giờ.

### 0.1 Tài khoản dịch vụ

🔴

**Cách làm.** Tạo tài khoản, bật xác thực hai lớp cho **mọi** tài khoản bên dưới, và lưu mã khôi phục vào trình quản lý mật khẩu.

| Dịch vụ | Dùng ở bước | Lưu ý khi tạo |
| --- | --- | --- |
| Cloudflare | 3.1, 3.4, 4.4, 4.5, 4.8 | Một tài khoản cho cả DNS, R2, Turnstile và Access (miễn phí tới 50 người dùng) |
| Nhà cung cấp VPS | 4.1 | Hai máy: staging và production |
| Resend | 3.2 | Chọn vùng gửi Tokyo (`ap-northeast-1`), gần Việt Nam nhất |
| SePay | 1.2, 7.1 | Liên kết tài khoản ngân hàng **đứng tên doanh nghiệp**. Tạo API key ở "Cài đặt công ty > API Keys" (key cho API v2) |
| Sentry | 5.2 | Một project, hai môi trường `staging` và `production` |
| Grafana Cloud | 5.4 | Một stack |

**Kiểm tra.**
- [ ] Đăng nhập được từng dịch vụ bằng hai lớp.
- [ ] Đăng xuất rồi đăng nhập lại bằng mã khôi phục được ít nhất một lần, ở dịch vụ quan trọng nhất là Cloudflare.

**Đạt khi** bạn vào lại được mọi dịch vụ kể cả khi mất điện thoại.

### 0.2 Tên miền và ba môi trường

🔴

**Cách làm.**
1. Mua tên miền, chuyển DNS về Cloudflare.
2. Dùng ba môi trường. Không môi trường nào dùng chung dữ liệu hay bí mật với môi trường khác.

| | Dev | Staging | Production |
| --- | --- | --- | --- |
| Chạy ở | Máy của bạn, `docker-compose.yml` | Máy ở nhà, cạnh Coolify, `compose.prod.yml` ([4.1](#41-máy-chủ)) | VPS lớn, `compose.prod.yml` |
| Trang web | `localhost:3000` | `staging.<domain>` | `<domain>` |
| API cho SePay, Resend và ứng dụng khác | `localhost:8000` | `api-staging.<domain>` | `api.<domain>` |
| Trang admin và API của nó | như trên | `admin-staging.<domain>` | `admin.<domain>` |
| Ảnh | MinIO trong `docker-compose.yml`, `localhost:9000/eventhub-media` | R2, `eventhub-media-staging.<domain>` | R2, `media.<domain>` |
| Email | Mailpit | Resend, gửi từ `mail-staging.<domain>` | Resend, gửi từ `mail.<domain>` |
| SePay | Chế độ Test | Chế độ Test | Chế độ Live |
| Ai vào được | Bạn | Bạn (qua Cloudflare Access) | Mọi người |
| `APP_ENV` | `development` | `production` | `production` |

Staging cũng đặt `APP_ENV=production`, để lỗi thiếu cấu hình lộ ra ở đó chứ không phải ở máy thật.

Nếu tên miền còn dùng cho trang khác thì `api`, `admin` hoặc `media` có thể đã có chủ. Khi đó dùng `api-eventhub.<domain>`, `admin-eventhub.<domain>` và `eventhub-media.<domain>`. nginx chỉ mở API cho admin ở tên bắt đầu bằng `admin.` hoặc `admin-`; mọi tên khác đều nhận trang web và API công khai.

**Kiểm tra.** `dig +short NS <domain>` trả về máy chủ tên miền của Cloudflare.

**Đạt khi** bảng trên đã điền đủ tên miền thật của bạn, lưu ở nơi riêng tư.

### 0.3 Nơi cất bí mật

🔴

**Cách làm.**
1. Tạo một kho "EventHub" trong trình quản lý mật khẩu, có ba mục con theo ba môi trường.
2. Mỗi bí mật ở [Phụ lục B](#phụ-lục-b-biến-môi-trường) là một mục, ghi kèm ngày tạo và nơi đang dùng.
3. Trên máy chủ, bí mật nằm trong `/srv/eventhub/.env*`, quyền `600`. Trên GitHub, chỉ khoá SSH để deploy nằm trong Environment Secrets.

**Kiểm tra.** Tìm trong lịch sử git xem đã từng lộ bí mật chưa:

```bash
docker run --rm -v "$PWD:/repo:ro" zricethezav/gitleaks:latest git /repo
```

Mong đợi: `no leaks found`. Nếu có, **đổi bí mật đó ngay**. Xoá khỏi lịch sử git là không đủ, vì repo công khai có thể đã bị sao chép.

**Đạt khi** không bí mật nào chỉ tồn tại ở một máy duy nhất.

---

## Giai đoạn 1: Sửa lỗi đã xác nhận

Các bước 🧪 ở đây đã được viết thử trong một bản clone và chạy với 105 test, trong đó các test mới **trượt trên code hiện tại** và đạt sau khi sửa.

### 1.1 Một lần chuyển tiền chỉ được tính một lần

🔴 🧪 · 0,5 ngày

**Vì sao.** Webhook của SePay gửi `id` là số nguyên, ví dụ `92704`. API giao dịch v2 trả `id` là UUID. Tài liệu SePay không ghi ở đâu rằng hai ID này tương ứng với nhau. Code hiện tại chỉ chống trùng theo ID (`provider_transaction_id`), nên nếu hai ID khác nhau thì cùng một lần chuyển tiền được ghi hai dòng, và `_received()` cộng cả hai.

Kịch bản đã tái hiện: đơn 2.500.000đ, khách chuyển 1.250.000đ. Webhook ghi nhận, đơn vẫn `PENDING`. Lượt giữ quá hạn, đối soát thấy lại đúng giao dịch đó với ID khác và ghi thêm 1.250.000đ. Đơn thành `PAID`, khách nhận vé với nửa giá. Đây là trường hợp #129, nhưng hậu quả nặng hơn mô tả ở đó.

**Cách làm.** Chống trùng thêm theo **mã tham chiếu của ngân hàng**, vì cả webhook (`referenceCode`) và API (`reference_number`) đều có mã này.

1. Migration mới:
   - Thêm cột `payment_events.bank_reference text NULL`.
   - Điền lại từ dữ liệu cũ: `UPDATE payment_events SET bank_reference = NULLIF(trim(payload->>'referenceCode'), '')`.
   - Tạo unique index `uq_payment_events_bank_reference` trên `(provider, bank_reference, amount)` với điều kiện `bank_reference IS NOT NULL`. Nếu tạo index báo trùng thì đừng xoá dữ liệu: hãy xem từng cặp, vì một trong hai là giao dịch đã bị tính hai lần.
2. Trong `app/payments/router.py`, mọi giao dịch đi qua một kiểu chung:

```python
class Transfer(NamedTuple):
    """One incoming bank transfer, whichever way SePay reported it."""

    transaction_id: str
    amount: int
    content: str
    bank_reference: str
    payload: dict

def _bank_reference(code: str | None, date: str, content: str) -> str:
    """What identifies a transfer in both the webhook and the API. Some banks send no
    reference code; the time and content are the next best thing both sides share."""
    return (code or "").strip() or f"{date} {content}".strip()
```

3. Đổi chữ ký thành `record_payment(session: AsyncSession, transfer: Transfer) -> str | None`. Câu INSERT ghi thêm `bank_reference`, và dùng `.on_conflict_do_nothing()` **không kèm** `index_elements`, để vi phạm unique index nào cũng được coi là trùng.
4. `SepayTransfer` (body webhook) nhận thêm `referenceCode: str | None = None` và `transactionDate: str = ""`.

**Chú ý khi sửa test.** Hàm `webhook()` trong `tests/test_payments.py` đang dùng một `referenceCode` cố định cho mọi giao dịch. Sau bước này, hai lần chuyển khác nhau sẽ bị coi là một. Đổi thành `f"FT{transaction_id}"`.

**Kiểm tra.** Test mới trong `tests/test_payments.py`:

```python
async def test_one_transfer_seen_by_webhook_and_api_counts_once(client, make_user, show, monkeypatch):
    _, h = await make_user()
    seats = [s["seat_id"] for s in await seat_map(client, show)]
    order = await checkout(client, h, show, seats[:1])
    half, content = order["total"] // 2, f"{order['payment']['reference']} ck"
    await webhook(client, half, content, transaction_id=92704, reference_code="FT26354ABC")
    await overdue(order["hold_id"])

    async def same_transfer(since):
        uuid_id = "a1b2c3d4-e5f6-7890-abcd-ef1234567890"
        return [payments.Transfer(uuid_id, half, content, "FT26354ABC", {})]

    monkeypatch.setattr(payments, "find_transfers", same_transfer)
    await payments.reconcile_payments()
    r = (await client.get(f"/orders/{order['id']}", headers=h)).json()
    assert (r["status"], r["amount_received"]) == ("PENDING", half)
```

- [x] Trên code cũ: trượt, vì đơn thành `PAID` và `amount_received` gấp đôi.
- [x] Sau khi sửa: đạt, và mọi test thanh toán cũ vẫn đạt.

**Đạt khi** test trên đạt. Giả định "hai mã tham chiếu giống nhau" vẫn phải kiểm chứng bằng tiền thật ở [bước 7.1](#71-kiểm-chứng-sepay-bằng-tiền-thật).

Ở chế độ Test, trên staging (21/12/2026): webhook và API v2 cho cùng một lần chuyển hai mã giao dịch khác nhau, một số và một UUID, nhưng cùng mã tham chiếu. Staging chỉ ghi một dòng cho lần chuyển đó. Chế độ Test không qua ngân hàng thật, nên bước 7.1 vẫn cần.

**21/12/2026, sửa lại 23/12/2026:** nếu ngân hàng dùng lại một mã tham chiếu cho hai lần chuyển cùng số tiền, lần sau trông như bản lặp. Chưa biết có ngân hàng nào làm vậy không ([7.1](#71-kiểm-chứng-sepay-bằng-tiền-thật) sẽ cho biết). Trước đó lần sau bị bỏ. Nay nếu nó mang mã của một đơn khác thì nó được lưu thành `UNMATCHED`, dù đến qua webhook hay chỉ qua đối soát, kèm một log mức `ERROR`, tức có trên Sentry, và admin gắn vào đơn được (`test_a_transfer_with_the_bank_reference_of_another_orders_is_kept_for_an_admin`). Cùng một lần chuyển, thấy qua webhook rồi qua API với ID khác, thì cùng đơn nên vẫn chỉ tính một lần. (đã sửa 02/01/2027) Hai lần chuyển cùng không có mã đơn nào thì so nội dung: khác nội dung thì lần sau cũng được lưu như vậy (`test_transfers_that_name_no_order_are_told_apart_by_their_text`). Còn một trường hợp chưa phát hiện được: nội dung cũng giống hệt nhau.

### 1.2 Đối soát qua API v2, không bỏ sót, không kẹt

🔴 🧪 · 1 ngày · sau 1.1

**Vì sao.** Bốn vấn đề ở cùng một hàm:
- Code gọi API v1 (`my.sepay.vn/userapi`). SePay ghi rằng v1 không còn được phát triển và khuyên dùng v2.
- Không phân trang (#128), nên ngày bán đông có thể bỏ sót giao dịch.
- Một giao dịch hay một đơn gây lỗi làm dừng cả lượt. Lượt sau gặp lại đúng lỗi đó, nên ghế của **mọi** đơn quá hạn bị giữ mãi.
- Đối soát chỉ nhìn các lượt giữ đang quá hạn. Nếu webhook mất và tiền về sau khi đơn đã hết hạn, tiền đó không bao giờ được ghi nhận (phần còn lại của #127). SePay ngừng gửi lại webhook sau khoảng 33 phút.

**Cách làm.** Trong `app/payments/router.py`:

1. `find_transfers(since: datetime) -> list[Transfer]` gọi `GET {SEPAY_API_URL}/transactions`, mặc định mới là `https://userapi.sepay.vn/v2`:

| Tham số | Giá trị |
| --- | --- |
| `transfer_type` | `in` |
| `transaction_date_from` | `since` theo giờ Việt Nam, dạng `YYYY-MM-DD HH:MM:SS` |
| `transaction_date_sort` | `asc` |
| `per_page` | `100` (tối đa) |
| `page` | tăng dần tới khi `meta.pagination.has_more` là `false` |

   Nghỉ 0,4 giây sau mỗi trang, tính chung cho mọi việc đang hỏi SePay, vì v2 cho tối đa 3 request mỗi giây cho mỗi IP. Kiểm tra từng giao dịch bằng model Pydantic; giao dịch nào không đọc được thì ghi log và bỏ qua, không làm hỏng cả trang. Chỉ lấy giao dịch có `BANK_ACCOUNT_NUMBER` trùng `account_number` hoặc `va`, giống luật của webhook (#108), và giao dịch vào tài khoản khác nhưng có mã đơn, để giữ lại cho admin.

2. `_record_missing(since) -> tuple[int, bool]`: lấy từng trang, bỏ các giao dịch đã gắn vào đơn bằng **một** câu query mỗi trang, rồi ghi ngay từng giao dịch còn lại trong transaction riêng, có `try/except` riêng. SePay lỗi giữa chừng thì các trang trước đã được ghi.

3. `sweep_transfers(hours=None) -> int`: gọi `_record_missing` từ 2 giờ trước lượt quét gần nhất chạy trọn; worker vừa khởi động thì từ 48 giờ trước. Worker chạy mỗi 10 phút. Hàm này bắt được tiền về muộn và tiền không khớp đơn nào mà webhook bị mất. Cần nhìn lại xa hơn 48 giờ thì chạy tay với `hours` ([D.1](#d1-api-không-trả-lời)).

4. `reconcile_payments()` còn lại ba việc: tìm lượt giữ quá hạn, gọi `_record_missing` từ lúc tạo đơn cũ nhất, rồi gia hạn hoặc nhả từng đơn. Mỗi đơn một `try/except`:

```python
    await _record_missing(min(d.created_at for d in due))
    for order_id, _, hold_id in due:
        try:  # one broken order must not keep the others' seats off sale
            async with SessionLocal() as session:
                await _extend_or_release(session, order_id, hold_id)
                await session.commit()
        except Exception:
            log.exception("order %s could not be reconciled", order_id)
```

**Kiểm tra.** Bốn test mới:
- [x] `test_find_transfers_reads_every_page_of_sepay_v2`: dùng `httpx.MockTransport` trả hai trang đúng mẫu JSON trong tài liệu SePay, có một giao dịch của tài khoản khác và một giao dịch thiếu trường. Mong đợi đúng hai giao dịch hợp lệ, gồm một giao dịch vào tài khoản ảo.
- [x] `test_one_broken_transfer_does_not_stop_reconciliation`: ba đơn quá hạn, giao dịch đầu có ký tự NUL mà Postgres không lưu được. Mong đợi đơn thứ hai `SOLD`, ghế của hai đơn kia được nhả.
- [x] `test_sweep_records_a_transfer_whose_order_already_expired` (trong code tên là `test_sweep_records_a_late_transfer_whose_webhook_was_lost`): đơn đã `EXPIRED`, tiền về sau, không có webhook. `sweep_transfers()` trả 1, chạy lần hai trả 0, đơn thành `PAID`.
- [x] Các test đối soát cũ, sau khi đổi `find_transfers` giả sang trả `Transfer`.

Thử với API thật, bằng token ở chế độ Test:

```bash
curl -s -H "Authorization: Bearer $SEPAY_API_TOKEN" \
  'https://userapi.sepay.vn/v2/transactions?transfer_type=in&per_page=2' | jq '.data[0], .meta'
```

**Đạt khi** bốn test đạt và lệnh `curl` trả về đúng các trường mà code đọc.

- [x] Đã thử ngày 17/12/2026 với giao dịch thật 2.000đ vào VA BIDV: `id`, `transaction_date`, `account_number`, `va`, `transaction_content`, `reference_number` là chuỗi, `amount_in` là số, `meta.pagination.has_more` có mặt. `find_transfers` gọi API thật trả đúng giao dịch đó.
- 21/12/2026, staging với SePay chế độ Test: token tạo trong Test mode (menu API Access) chỉ dùng được với `https://userapi-sandbox.sepay.vn/v2`, nên staging đặt `SEPAY_API_URL` như vậy ([Phụ lục B](#phụ-lục-b-biến-môi-trường)). Token Live gọi địa chỉ thật thì nhận 200 với danh sách rỗng: không có lỗi nào, đối soát chỉ im lặng không thấy giao dịch Test. Sau khi sửa, `sweep_transfers` ghi đủ 7 giao dịch thử mà webhook đã bỏ sót.

**20/12/2026:** bước nhả ghế không còn phụ thuộc vào bước hỏi SePay. Trước đó, câu trả lời có `"meta": null`, một giao dịch `null`, ký tự NUL hay `has_more` mãi là `true` làm dừng cả lượt, và ghế của mọi đơn quá hạn bị giữ (`test_no_answer_of_sepay_keeps_seats_off_sale`). Nếu chỉ là `null`, các giao dịch khác trong câu trả lời vẫn được ghi (`test_a_transfer_is_recorded_however_odd_the_answer_around_it`).

**23/12/2026:** SePay hỏng cả webhook lẫn API lâu hơn 2 giờ thì tiền khách chuyển trong lúc đó không được ghi ở đâu, và không có gì báo là phải quét tay. Nay mỗi lượt quét nhìn lại tới lượt gần nhất chạy trọn (`test_a_sweep_looks_back_to_the_last_one_that_finished`), và từng trang được ghi ngay khi tải xong (`test_transfers_loaded_before_sepay_fails_are_recorded`). Giao dịch nào chưa lưu được, ví dụ vì đơn đang bị khoá, thì lượt sau thử lại, dù nó cũ bao lâu (`test_a_transfer_that_could_not_be_saved_is_tried_again_however_old`).

### 1.3 Đăng nhập dồn không làm sập máy chủ

🔴 🧪 · 0,25 ngày

**Vì sao.** Mỗi lần kiểm tra mật khẩu, argon2 dùng 64 MB RAM. Code chạy nó trong nhóm 40 luồng, nên một process có thể cần tới 2,5 GB. Email không tồn tại cũng tốn như vậy, vì code cố ý băm một mật khẩu giả để không lộ email nào có tài khoản. Giới hạn theo IP hiện cho 100 lần trong 15 phút, không đủ chặn.

| Phép thử (2 container, mỗi cái 768 MB, không swap) | Trước | Sau |
| --- | --- | --- |
| 300 người đăng nhập cùng lúc | Cả hai container bị giết sau 1 giây | 300 lần thành công trong 4 giây, RAM cao nhất 347 MB |
| 60 request từ một IP, email không có thật | Cả hai container bị giết, 60 lỗi 502 | 60 lần 401, lượt chậm nhất 1,6 giây, không container nào khởi động lại (staging, bốn container, 24/12/2026) |

Ngoài ra, hàm `login` giữ một kết nối DB trong suốt lúc băm, nên một đợt đăng nhập chiếm hết 15 kết nối của process.

**Cách làm.**
1. Trong `app/auth/security.py`:

```python
# Each hash takes 64 MiB, and the thread pool would run 40 at once: 2.5 GB in one process.
_hashing = asyncio.Semaphore(4)

async def in_hash_thread(function, *args):
    """Runs hash_password or verify_password off the event loop, a few at a time."""
    async with _hashing:
        return await run_in_threadpool(function, *args)
```

2. Trong `app/auth/router.py`, thay mọi `run_in_threadpool(...)` bằng `in_hash_thread(...)`.
3. Trong `login`, thêm `await session.commit()` ngay sau `_find_by_email(...)`, để trả kết nối về pool trước khi băm.

**Kiểm tra.**
- [x] `test_login_does_not_hold_a_connection_while_hashing`: thay `verify_password` bằng hàm ghi lại `engine.pool.checkedout()`. Mong đợi `[0]`, code cũ cho `[1]`.
- [x] `test_only_a_few_passwords_are_hashed_at_once`: 30 lượt đăng nhập cùng lúc, đếm số hàm băm chạy đồng thời. Mong đợi tối đa 4.
- [x] Ở staging, sau bước 4.2: lặp lại phép thử 300 người, rồi `docker inspect -f '{{.RestartCount}}' eventhub-prod-api_a-1` phải là `0`. Ngày 24/12/2026, bốn API: 300 lần thành công, lượt chậm nhất 8,1 giây, RAM cao nhất 394 MB trên 768 MB, không container nào khởi động lại.

**Đạt khi** hai test đạt, và phép thử ở staging không làm container khởi động lại.

### 1.4 Worker: mỗi việc một vòng lặp

🔴 🧪 · 0,5 ngày

**Vì sao.** `app/worker.py` chạy các việc nối tiếp nhau. Khi SMTP treo, mỗi lượt gửi tới 100 email, mỗi email chờ tối đa 10 giây, tức khoảng 17 phút. Trong lúc đó không ghế nào được nhả, trong khi US-13 yêu cầu dưới 60 giây. Phát vé cũng phải xếp hàng sau email.

**Cách làm.**
1. `process_outbox` nhận thêm danh sách loại sự kiện cần xử lý, và lọc `Outbox.event_type.in_(handlers)`. Từ đó có hai hàm: `issue_tickets()` và `send_emails()`.
2. `app/worker.py` chạy mỗi việc trong một task riêng:

```python
JOBS = [
    (issue_tickets, 2),  # US-24: tickets a few seconds after payment
    *[(send_emails, 2)] * EMAIL_SENDERS,  # 4: SMTP waits on the network, SKIP LOCKED keeps them apart
    (release_expired_holds, 10),  # US-13: seats back within 60 seconds of expiry
    (reconcile_payments, 60),  # US-23: every minute
    (sweep_transfers, 600),
    (measure, 60),  # added in 5.4
    (delete_old_rows, 24 * 3600),  # added on 24/12/2026
]

async def main() -> None:
    """Every job runs on its own, so a slow mail server cannot keep seats off sale."""
    await asyncio.gather(*(run_every(*job) for job in JOBS))
```

   `run_every` chạy việc, bắt mọi lỗi bằng `log.exception`, rồi ngủ `every` giây.

3. Sau mỗi lượt thành công, `run_every` chạm vào file `/tmp/worker-alive`. Docker dùng tuổi của file này để biết worker còn sống ([4.2](#42-compose-cho-production)).

**Kiểm tra.**
- [x] `test_slow_mail_server_does_not_keep_seats_off_sale`: 8 email, mỗi email mất 1 giây, một lượt giữ đã quá hạn. Mong đợi ghế được nhả trong vòng 1 giây kể từ khi worker chạy. Code cũ trượt.

**Đạt khi** test trên đạt và `uv run python -m app.worker` chạy bình thường ở máy dev.

**Cập nhật (24/12/2026): worker treo hay dừng không còn giữ ghế lại.** Trước đó một việc chờ mãi một máy chủ không trả lời thì không báo lỗi và không chạy lần nào nữa, còn file `/tmp/worker-alive` vẫn mới vì các việc khác cũng chạm vào nó.
- Mỗi lượt chạy có hạn trong `run_every`: 5 phút, riêng gửi email và quét bù giao dịch là 1 giờ vì có thể chạy lâu thật. Quá hạn thì lượt đó bị bỏ và ghi lỗi, lượt sau chạy lại từ đầu. Đã thử với một kết nối Postgres chết ngầm (không gói tin nào đi qua, không báo ngắt): việc đó chạy lại được sau 3,4 giây với hạn 1 giây.
- Có gì đó chặn cả tiến trình thì không hạn nào ở trên chạy được. Khi đó `faulthandler` in ra chỗ đang kẹt và cho worker thoát sau 60 giây, rồi Docker bật lại.
- Ghế của lượt giữ quá hạn không đợi worker nữa: sơ đồ ghế hiện là còn trống, và `POST /holds` tự nhả các ghế được hỏi. Đo trên show 20.000 ghế: câu nhả ghế vẫn dưới 0,1 ms khi không có gì quá hạn, 0,5 ms khi 5.000 lượt giữ quá hạn; đọc trạng thái ghế từ 2,5 thành 2,8 ms. Viết kiểu `IN (SELECT ... LIMIT 1000)` thì Postgres đọc cả bảng `holds`, 6 ms mỗi lần giữ ghế.

### 1.5 Gửi mail an toàn

🔴 🧪 · 0,25 ngày

**Vì sao.** Hai lỗi trong `app/mailer.py` mà test không thấy, vì mọi test đều thay `send_email` bằng hàm giả:
- Tiêu đề sự kiện có ký tự xuống dòng làm `EmailMessage` báo lỗi. Email vé thử đủ 10 lần rồi bị bỏ.
- `smtp.starttls()` không có tham số thì mã hoá nhưng **không kiểm tra chứng chỉ**. Kẻ đứng giữa đọc được mật khẩu SMTP và mã vé.

**Cách làm.**

```python
    msg["Subject"] = " ".join(subject.split())  # a line break in a header raises ValueError
    ...
            # Without a context, smtplib encrypts but never checks who it is talking to.
            smtp.starttls(context=ssl.create_default_context())
```

Sửa ở `mailer.py` chứ không ở chỗ nhập tiêu đề, vì mọi email đều đi qua đây, kể cả tiêu đề đã lưu từ trước.

**Kiểm tra.**
- [x] `test_ticket_email_survives_a_line_break_in_the_event_title`: thay `smtplib.SMTP` bằng lớp giả ghi lại `context` và `msg`, rồi chạy luồng mua vé thật. Mong đợi `Subject` là `"Vé của bạn: Dem nhac Ha Noi"`, `context.verify_mode == ssl.CERT_REQUIRED`, và outbox không còn sự kiện chưa xử lý.

**Đạt khi** test đạt và coverage của `app/mailer.py` trên 80% (hiện tại 91%).

### 1.6 Production không khởi động khi thiếu cấu hình

🔴 🧪 · 0,25 ngày

**Vì sao.** Thiếu `SMTP_HOST` thì app vẫn chạy, ghi nội dung email ra log, và **đánh dấu là đã gửi**. Khách không nhận được vé mà không có lỗi nào. `PUBLIC_BASE_URL` quên sửa thì link đặt lại mật khẩu trỏ về `localhost`.

**Cách làm.** Trong `app/config.py`, đổi `_production_needs_payment_settings` thành `_production_needs_real_settings`:
1. Thêm `smtp_host` vào danh sách bắt buộc.
2. Từ chối `public_base_url` không bắt đầu bằng `https://`.
3. Các bước sau thêm tiếp biến của mình vào đây. Danh sách cuối cùng là cột "Bắt buộc ở production" trong [Phụ lục B](#phụ-lục-b-biến-môi-trường), trừ sáu biến ghi ngay dưới bảng đó.

**Kiểm tra.**
- [x] `test_production_requires_real_settings`: cấu hình đủ thì khởi tạo được; bỏ từng biến một thì `ValidationError` phải nêu đúng tên biến đó.
- [x] 20/12/2026: thêm `SMTP_USER` và `SMTP_PASSWORD`, đã có ở Phụ lục B nhưng code bỏ sót. Thiếu `SMTP_USER` thì email chứa link và mã vé được gửi không mã hoá, không đăng nhập.

**Đạt khi** test đạt.

### 1.7 Quá tải trả 503, dữ liệu xấu trả 4xx

🔴 🧪 · 0,5 ngày

**Vì sao.**
- Khi hết kết nối, request chờ tới 30 giây rồi nhận 500. Trong lúc đó request mới dồn thêm.
- Không có giới hạn thời gian cho câu query hay cho việc chờ khoá.
- Vài dữ liệu xấu trả 500 thay vì 4xx: ký tự NUL trong văn bản, cursor bị sửa, chữ ký webhook có ký tự ngoài ASCII. Mỗi lỗi 500 giả làm cảnh báo thật khó thấy hơn.

**Cách làm.**
1. `app/db.py`: `pool_size=settings.db_pool_size` (mặc định 15), `max_overflow=0`, `pool_timeout=3`.
2. `app/errors.py`: thêm một handler cho `sqlalchemy.exc.TimeoutError` và `DBAPIError`:

| Trường hợp | Trả về |
| --- | --- |
| `sqlstate` bắt đầu bằng `22` (giá trị Postgres không lưu được) | 422 `VALIDATION_ERROR` |
| Hết kết nối trong pool; `55P03` chờ khoá quá lâu; `57014` query quá lâu; `53300` Postgres hết kết nối | 503 `SERVICE_UNAVAILABLE`, kèm `Retry-After: 2` |
| Từ 24/12/2026: Postgres đang tắt hoặc đang khởi động (`57P..`), không nối được hoặc mất kết nối (`08...`), không trả lời trong 15 giây | Cũng 503. Mỗi lỗi 503 của bảng này để lại một dòng `PostgreSQL is busy or away` kèm lý do trong log |
| Còn lại | `raise exc`, để thành 500 và có traceback |

3. `app/schemas.py`: `decode_cursor` bắt thêm `AttributeError`.
4. `app/payments/router.py`: so chữ ký bằng `bytes` (`expected.encode()`, `signature.encode()`), và dùng `timestamp.isdecimal()` thay cho `isdigit()`.
5. Giới hạn thời gian đặt ở user của Postgres, để có tác dụng cả khi đi qua PgBouncer. Ở dev, chạy một lần các lệnh dưới đây. Ở staging và production, chúng nằm sẵn trong `app-role.sql` ([4.2](#42-compose-cho-production)):

```sql
ALTER ROLE eventhub SET statement_timeout = '10s';
ALTER ROLE eventhub SET lock_timeout = '5s';
ALTER ROLE eventhub SET idle_in_transaction_session_timeout = '60s';
```

   60 giây ở dòng cuối là vì worker giữ transaction trong lúc gửi email (từ 24/12/2026 không còn giữ, xem [6.5](#65-các-điểm-chưa-tối-ưu-còn-lại)). Migration cần lâu hơn thì tự đặt `SET statement_timeout = 0` trong file migration.

**Kiểm tra.**
- [x] `test_bad_input_is_a_422_not_a_500`, với `city="\x00"` và với cursor có `i` là số.
- [x] `test_webhook_with_non_ascii_headers_is_a_401`.
- [x] `test_overload_is_a_503_with_retry_after` và `test_statement_timeout_is_a_503`.
- [x] Ở dev: `docker compose exec postgres psql -U eventhub -c "SHOW statement_timeout"` trả `10s`.

**Đạt khi** các test đạt, và `docs/api.md` mục 1.1 ghi 503 kèm `Retry-After`.

**24/12/2026:** Postgres khởi động lại thì mọi request cần DB nhận 500, vì asyncpg báo lỗi mất kết nối theo bốn kiểu khác nhau và `app/errors.py` không biết kiểu nào. `statement_timeout` lại do chính Postgres tính, nên Postgres (hoặc mạng tới nó) **treo** thì không ai dừng câu query: request chờ, và giữ kết nối, cho tới khi hết treo. Nay `app/db.py` cho 5 giây để kết nối và 15 giây cho một câu query, lớn hơn 10 giây của Postgres và nhỏ hơn 30 giây của nginx. Đo ở máy dev, một process, mỗi bài một lượt (số request lỗi khác nhau vì Postgres mất 0,9 và 1,9 giây để khởi động lại):

| | Trước | Sau |
| --- | --- | --- |
| Khởi động lại Postgres trong lúc có tải: request lỗi | 272, toàn bộ là 500 | 72, toàn bộ là 503 |
| Postgres đứng hình 45 giây: request chờ lâu nhất | 45,5 giây (nginx cắt ở giây 30) | 17,5 giây |
| Request tốt đầu tiên sau khi hết đứng hình | 1,0 giây | 0,5 giây |

Test: `test_no_connection_to_the_database_is_a_503`, `test_a_query_cut_off_by_a_restart_is_a_503`, `test_a_connection_lost_between_two_queries_is_a_503`, `test_a_database_that_stops_answering_is_a_503`.

### 1.8 Nhật ký thao tác của admin

🔴 🧪 · 0,5 ngày

**Vì sao.** Hiện không có cách nào biết **ai** đã đánh dấu hoàn tiền, gắn giao dịch vào đơn, hay cấp quyền admin. Khi có tranh chấp hoặc mất tài khoản, bạn không có bằng chứng. Ghi chú của `resolve_payment` giờ cũng được nối xuống dòng sau ghi chú của `apply_payment` thay vì ghi đè.

**Cách làm.**
1. Bảng mới `admin_actions`:

| Cột | Kiểu | Ghi chú |
| --- | --- | --- |
| `id` | `uuid` | `uuidv7()` |
| `admin_id` | `uuid` | FK → `users` |
| `action` | `text` | `refund_order`, `resolve_order`, `resolve_payment`, `apply_payment`, `set_role`, `approve_event`, `reject_event`, `create_venue`, `delete_venue` |
| `target_id` | `uuid` | Đơn, giao dịch, người dùng hoặc sự kiện |
| `details` | `jsonb` | Ghi chú, role mới, đơn được gắn |
| `created_at` | `timestamptz` | Index `(target_id, created_at, id)` |

2. Trong `app/admin/router.py`, dùng một dependency chung, để ghi nhật ký trong **cùng transaction** với thao tác:

`admin_only = require_role("admin")` đã có ở đầu router, và `set_role` dùng chung đối tượng này. Vì vậy `Audit` lấy admin mà không phải kiểm quyền thêm lần nào.

```python
class Audit:
    """`audit: Audit = Depends()`, then `audit("refund_order", order_id, note=...)` before the
    commit, so an action and its record are saved together or not at all."""

    def __init__(self, admin: User = Depends(admin_only), session: AsyncSession = Depends(get_session)):
        self.admin, self.session = admin, session

    def __call__(self, action: str, target_id: uuid.UUID, **details) -> None:
        self.session.add(AdminAction(admin_id=self.admin.id, action=action, target_id=target_id, details=details))
```

3. Gọi `audit(...)` ở cả chín endpoint thay đổi dữ liệu, trước khi commit. Endpoint thứ chín là `delete_venue` của [3.14](#314-các-luật-nghiệp-vụ-nhỏ) #59.
4. `GET /admin/actions?target_id=`, có phân trang, mới nhất trước. `target_id` là bắt buộc, vì index bắt đầu bằng cột đó.

**Kiểm tra.**
- [x] `test_admin_actions_are_recorded_with_the_admin`: đổi role thành công thì có đúng một dòng mang ID của admin đó. Thao tác trả 404 thì không có dòng nào.
- [x] `test_every_admin_write_is_audited`: mọi route `POST`, `PATCH`, `DELETE` của router admin đều phụ thuộc `Audit`. Thêm endpoint ghi mà quên `Audit` thì test này đỏ.

**Đạt khi** mọi endpoint `POST`, `PATCH` dưới `/admin` đều để lại dấu vết.

### 1.9 Redis sập không kéo cả app xuống

🔴 🧪 · 0,1 ngày

**Vì sao.** `/health/ready` trả 503 khi Redis sập. Công cụ cân bằng tải dựa vào đó sẽ ngắt **mọi** bản API cùng lúc, trong khi app vẫn bán được vé (trừ show bật hàng chờ). Như vậy là trái với Quyết định 7 trong `requirements.md`.

**Cách làm.** Trong `app/health.py`: chỉ Postgres quyết định mã trạng thái. Redis hỏng thì trả `200` với `"status": "degraded"`.

**Kiểm tra.**
- [x] `test_only_the_database_takes_an_instance_out_of_rotation`: Redis hỏng thì `(200, "degraded")`, Postgres hỏng thì `(503, "error")`.

**Đạt khi** test đạt. Việc báo động khi Redis hỏng thuộc về [5.5](#55-cảnh-báo).

**21/12/2026:** Redis **treo** (nhận kết nối nhưng không trả lời) còn tệ hơn Redis sập. redis-py mặc định chờ mỗi lệnh 5 giây, trong khi lượt giữ ghế đã đọc user từ DB và giữ kết nối suốt lúc chờ. Pool chỉ có 15 kết nối mỗi process, nên vài chục lượt giữ ghế là webhook thanh toán nhận 503. Đã sửa ba chỗ:
- Mỗi lệnh Redis chờ tối đa 1 giây (`socket_timeout`, `socket_connect_timeout` trong `app/db.py`). Test: `test_a_silent_redis_costs_a_call_one_second`, dùng một server nhận kết nối mà không trả lời.
- `POST /holds` đếm giới hạn tần suất theo token, **trước** khi đọc DB.
- `POST /shows/{id}/queue` trả kết nối DB về pool trước khi gọi script Redis.
- Danh sách show, trang sự kiện, sơ đồ ghế và trạng thái ghế đọc DB rồi mới ghi cache: `cache_put` và `cached` đóng session trước khi ghi. Chỗ này tìm thấy khi chuẩn bị bài đo Redis treo, sau commit đầu.

Test `test_waiting_on_redis_keeps_no_database_connection` đếm kết nối DB đang bị giữ lúc gọi Redis ở các luồng này: phải bằng 0. Thời gian chờ lấy kết nối từ pool Redis vẫn là 5 giây: khi CPU đầy, request xếp hàng chờ kết nối lâu hơn bình thường dù Redis vẫn khoẻ, và hạ xuống 1 giây sẽ làm hàng chờ trả 503 oan.

### 1.10 Dùng lại Idempotency-Key cho yêu cầu khác phải báo lỗi

🔴 🧪 · 0,25 ngày

**Vì sao.** Gửi lại key cũ với ghế khác thì hệ thống lặng lẽ trả lượt giữ cũ. Khách tưởng đã giữ được ghế mới (#76). `POST /orders` cũng bị như vậy với `hold_id` khác.

**Cách làm.** Khi tìm thấy bản ghi cũ theo key, so với yêu cầu hiện tại. Khác thì `raise idempotency_key_reused()` (422).
- `POST /holds`: so `show_id` và **tập** ghế. Thứ tự ghế không quan trọng.
- `POST /orders`: so `hold_id`.

**Kiểm tra.**
- [x] `test_key_reused_for_another_request_is_refused`: cùng key, cùng ghế, đảo thứ tự thì trả lượt giữ cũ; cùng key, ghế khác thì 422.

**Đạt khi** test đạt, `#76` trong `scenarios.md` chuyển thành ✅.

### 1.11 Không thêm hay xoá show khi sự kiện đang được gửi duyệt

🟡 🧪 · 0,25 ngày

**Vì sao.** `create_show`, `delete_show` và `upload_poster` đọc trạng thái sự kiện rồi mới ghi, không khoá. Lệnh "gửi duyệt" chen vào giữa được: đã tái hiện trên code hiện tại. Kết quả là admin có thể duyệt một sự kiện có show họ chưa nhìn thấy.

**Cách làm.** Thêm tham số `lock: bool = False` cho `_owned_event` và `_owned_show`, truyền `with_for_update=lock or None` vào `session.get`.
- `create_show` và `delete_show` gọi với `lock=True`. Với `delete_show`, khoá phải lấy ngay ở lần đọc đầu tiên trong `_owned_show`. Lý do: lần đọc sau, session chỉ trả lại object đã nạp và không đọc lại trạng thái.
- `submit_event` cũng phải gọi `_owned_event(..., lock=True)`, và phải gọi **trước** câu UPDATE. Nếu để câu UPDATE tự chờ khoá dòng, Postgres kiểm `EXISTS(show)` theo snapshot chụp lúc câu lệnh bắt đầu. Khi đó, show duy nhất bị xoá đúng lúc gửi duyệt vẫn được tính, và sự kiện thành `PENDING_REVIEW` dù không còn show nào. Bản đầu của bước này thiếu điểm này.
- `upload_poster` không giữ khoá trong lúc ghi ảnh. Ghi xong mới cập nhật `poster_url`, bằng UPDATE có điều kiện `status IN ('DRAFT', 'REJECTED')`. Không có dòng nào khớp thì trả 409. [Bước 3.1](#31-poster-lên-cloudflare-r2) giữ nguyên cách này khi chuyển sang R2.

**Kiểm tra.** Các test nằm trong `tests/test_admin.py`.
- [x] `test_submit_waits_for_a_show_being_added`: dùng `LOCK TABLE ticket_categories` để dừng `POST /shows` giữa chừng, rồi gọi `submit`. Mong đợi `submit` phải chờ. Code cũ trả 200 ngay.
- [x] `test_submit_while_the_only_show_is_deleted_is_refused`: xoá show duy nhất đúng lúc gửi duyệt. Xoá trả 204, gửi duyệt trả 409, sự kiện vẫn `DRAFT`.
- [x] `test_poster_uploaded_while_the_event_is_submitted_is_refused`: gửi duyệt trong lúc đang ghi ảnh. Upload trả 409, `poster_url` không đổi.

**Đạt khi** test đạt.

### 1.12 Cổng dev chỉ mở trên máy mình

🔴 · 0,1 ngày

**Vì sao.** `docker-compose.yml` mở Postgres, Redis và Mailpit ra mọi địa chỉ mạng (`0.0.0.0`), với mật khẩu mặc định và Redis không mật khẩu. Ai cùng mạng Wi-Fi cũng vào được.

**Cách làm.** Thêm `127.0.0.1:` trước cả bốn cổng: `"127.0.0.1:5432:5432"`, `"127.0.0.1:6379:6379"`, `"127.0.0.1:1025:1025"`, `"127.0.0.1:8025:8025"`.

**Kiểm tra.** Chạy `docker compose up -d`, rồi `docker compose ps`. Không còn dòng nào có `0.0.0.0` hay `[::]`.

**Đạt khi** bộ test vẫn chạy và cột `PORTS` chỉ có `127.0.0.1`.

### Cổng 1

Chỉ sang giai đoạn 2 khi:
- [x] Các bước 🔴 từ 1.1 đến 1.12 đã tick.
- [x] `uv run pytest -q --cov=app` đạt hết, coverage từ 90% trở lên. Ngày 24/12/2026: 347 test, 97%.
- [x] `uv run alembic upgrade head` chạy được trên DB dev có sẵn dữ liệu. Ngày 24/12/2026, trên một bản sao của DB dev: hai migration mới nhất chạy xong, số dòng không đổi.
- [x] `scenarios.md` đã đổi #76, #127, #128 thành ✅, và #129 ghi rõ "đã chống trùng theo mã ngân hàng, chờ kiểm chứng ở 7.1".

---

## Giai đoạn 2: Docker, CI, README

### 2.1 Dockerfile

🔴 🧪 · 0,5 ngày

**Vì sao.** `Dockerfile` đang rỗng. Không có image thì không có staging, không có deploy tự động, không quay lui được.

**Cách làm.**
1. Chép `Dockerfile` và `.dockerignore` từ [Phụ lục C.1](#c1-dockerfile-và-dockerignore). Các điểm chính:
   - Hai giai đoạn: giai đoạn đầu dùng `uv` cài thư viện từ `uv.lock`, giai đoạn sau chỉ chép `.venv` và code. Image cuối không có `uv`, test hay tài liệu.
   - Chạy bằng user `app`, không phải `root`.
   - `.dockerignore` chặn **tất cả** rồi mới cho phép từng thư mục. File `.env` không thể lọt vào image.
   - `--timeout-keep-alive 60` phải lớn hơn thời gian nginx giữ kết nối (30 giây). Ngược lại thì nginx có thể gửi request vào kết nối vừa bị đóng, và `POST` sẽ nhận 502.
   - `ARG RELEASE` ghi mã commit vào image.
2. `app/config.py` thêm `release: str = "dev"`. `GET /health/live` trả thêm `"release"`. Nhờ vậy luôn biết máy chủ đang chạy commit nào.

**Kiểm tra.**

```bash
docker build --build-arg RELEASE=$(git rev-parse HEAD) -t eventhub:test .
docker run --rm eventhub:test id -un                        # app
docker run --rm eventhub:test sh -c 'ls -a /srv'            # không có .env, tests, docs
docker run -d --rm --name eh -p 127.0.0.1:8001:8000 -e JWT_SECRET=$(openssl rand -hex 32) eventhub:test
sleep 3; curl -s localhost:8001/health/live                 # {"status":"ok","release":"<mã commit>"}
docker stop eh
```

**Đạt khi** bốn lệnh cho đúng kết quả ghi bên cạnh. Bản thử build mất 12 giây, image 401 MB.

### 2.2 CI

🔴 · 0,5 ngày · sau 2.1

**Vì sao.** Hiện test chỉ chạy khi bạn nhớ chạy. CI là điều kiện để deploy tự động.

**Cần có.** Không cần bí mật nào. Cố ý như vậy: job chạy code từ pull request không nên cầm chìa khoá.

**Cách làm.** Chép `.github/workflows/ci.yml` từ [Phụ lục C.2](#c2-github-actions). Hai job:

| Job | Làm gì |
| --- | --- |
| `test` | Dựng Postgres 18 và Redis 8, chạy ruff, pytest với coverage tối thiểu 90%, `alembic check`, lùi toàn bộ migration rồi tiến lại, và `uv audit` |
| `image` | Build image, chạy lên, gọi `/health/live` |

Mọi action đều ghim theo **mã commit**, không theo nhãn phiên bản. Lý do: tháng 3/2026, kẻ tấn công đã sửa 76 trên 77 nhãn của `aquasecurity/trivy-action` để đánh cắp bí mật trong CI. Nhãn sửa được, mã commit thì không.

**Kiểm tra.**
- [x] Trước khi push: `docker run --rm -v "$PWD:/repo:ro" -w /repo rhysd/actionlint:1.7.12` không báo gì. Chạy lại ngày 24/12/2026: sạch.
- [x] Push lên `dev`: cả hai job xanh, dưới 5 phút. Hai lần push ngày 24/12/2026: 2 phút 56 giây và 4 phút 12 giây.
- [x] Cố ý làm hỏng một test trong một pull request thử: CI phải đỏ. Ngày 24/12/2026, PR #18: 1 test hỏng, 346 đạt, job `test` đỏ và GitHub chặn gộp vào `main`. PR đã đóng, nhánh đã xoá.

**Đạt khi** ba điều trên đúng.

### 2.3 Bảo vệ repo

🔴 · 0,25 ngày · sau 2.2

**Cách làm.**
1. **`.gitignore`**: thêm đoạn sau. Hiện tại `.env.postgres` hay `.env.alloy` **không** bị bỏ qua.

```gitignore
# Server secrets and deploy state
.env.*
!.env.example
.release
.deploy.lock
```

2. **Luật cho nhánh `main`** (Settings → Rules → Rulesets): bắt buộc pull request, bắt buộc hai job `test` và `image` xanh, cấm force push, cấm xoá nhánh.
3. **Bảo mật** (Settings → Advanced Security): bật Dependabot alerts, secret scanning, push protection, và CodeQL ở chế độ mặc định. Tất cả miễn phí với repo công khai.
4. **Cập nhật tự động**: [`.github/dependabot.yml`](../.github/dependabot.yml) xem mỗi tuần các gói Python, GitHub Actions, Dockerfile và image trong các file compose. Bản Postgres lớn mới thì bỏ qua, vì nó không đọc được dữ liệu cũ. Thêm `/ops/pgbouncer` khi làm [8.3](#83-pgbouncer-và-postgres-riêng).

**Kiểm tra.**
- [x] `touch .env.postgres && git status --short` không hiện file đó.
- [x] `git push origin main` trực tiếp bị từ chối.

**Đạt khi** hai điều trên đúng.

**Kết quả (24/12/2026).** Đọc lại qua API của GitHub, chưa thử push thật lên `main`: ruleset đang Active, chỉ áp vào `main`, bắt buộc pull request, bắt buộc `test` và `image` đạt, cấm force push và xoá nhánh, không ai được bỏ qua. Ba chỗ dễ sai khi tạo lại:
- Nhánh mặc định của repo là `dev`, nên chọn nhánh bằng "Include by pattern" với `main`. "Include default branch" sẽ khoá nhầm `dev`.
- Chọn check `test` và `image`. `ci / test` và `ci / image` chỉ chạy sau khi gộp vào `main`, nên bắt buộc chúng thì pull request chờ mãi.
- Để trống "Require branches to be up to date before merging": `dev` không có các merge commit của `main`, nên pull request nào cũng sẽ bị chặn.

### 2.4 README

🔴 · 0,5 ngày

**Vì sao.** README vẫn ghi "design phase. Code starts next" và bảng Evidence trống, trong khi phần lõi đã xong. Với người xem repo hay nhà tuyển dụng, đây là trang đầu tiên họ đọc.

**Cách làm.**
1. Đổi dòng Status thành tình trạng thật.
2. Thêm "Chạy thử trong 2 phút": `docker compose up -d`, `uv sync`, `alembic upgrade head`, `uv run fastapi dev`, tạo admin bằng `app.seed`.
3. Điền bảng Evidence bằng link tới test và kết quả. Hiện đã có ngay hai dòng:
   - Giữ ghế: `test_only_one_of_100_concurrent_holds_wins`, 100 request × 50 vòng, đúng 1 người thắng mỗi vòng.
   - Thanh toán: `test_checkout_then_webhook_replayed_20_times_pays_once`, `test_reconciliation_recovers_50_dropped_webhooks`.
4. Thêm huy hiệu CI, sơ đồ hệ thống, link tới file này.
5. Bỏ câu nói về "gateway interface with a fake gateway": code không có lớp đó, test dùng `find_transfers` giả.
6. Cập nhật lại mục RPO và RTO sau [bước 4.8](#48-sao-lưu-và-khôi-phục).

**Kiểm tra.** Clone repo vào thư mục mới trên máy khác, làm đúng theo README.

**Đạt khi** API chạy được chỉ bằng những gì README viết, không cần hỏi thêm.

### Cổng 2

- [x] CI xanh trên `dev`, và `main` không nhận push trực tiếp. Từ 24/12/2026 ruleset của `main` đòi pull request, và hai job `test`, `image` phải xanh.
- [x] Image build từ CI chạy được ở máy bạn. Ngày 24/12/2026, image của `5687a50` trên máy dev, với DB và Redis trống: chạy migration, trả lời `/health/ready`, bán một đơn và gửi email vé. Máy Mac dùng chip ARM thì thêm `--platform linux/amd64`.

---

## Giai đoạn 3: Tính năng còn thiếu

Thứ tự trong giai đoạn này: 3.1 → 3.2 → 3.3 → 3.4 → 3.5 → 3.6 → 3.8 → 3.9 → 3.10, rồi mới tới các bước 🟡.

### 3.1 Poster lên Cloudflare R2

🔴 · 1 ngày

**Vì sao.** Poster đang nằm trên ổ đĩa của máy chạy app (#42). Từ bước 4.2 có hai container API với ổ đĩa chỉ đọc, nên cách này hỏng ngay. Poster cũ cũng không bao giờ bị xoá (#41).

**Cần có.**
- R2: tạo bucket `eventhub-media` (và `eventhub-media-staging`), gợi ý vị trí `apac`.
- Nối tên miền riêng `media.<domain>` trong phần cài đặt bucket. **Tắt** địa chỉ `r2.dev`: nó bị giới hạn tốc độ và không có cache.
- Một API token quyền **Object Read & Write**, chỉ cho bucket này. Nó cho ra Access Key ID và Secret Access Key.
- Dev và test không cần gì ở mục này: MinIO đã có trong `docker-compose.yml`, `boto3` đã cài, code đã viết. Thiết kế: [spec](superpowers/specs/2026-12-16-poster-object-storage-design.md).

**Cách làm.**
1. File mới `app/storage.py`, hai hàm:

```python
async def save_public(key: str, data: bytes, content_type: str) -> str:
    """Stores a file anyone may read and returns its URL."""

async def delete_public(url: str) -> None:
    """Deletes a file save_public stored. Logs a failure instead of raising."""
```

   Client tạo một lần cho mỗi process, gọi trong threadpool vì boto3 chặn luồng:

```python
boto3.client(
    "s3",
    endpoint_url=settings.s3_endpoint_url,  # MinIO in dev, https://<ACCOUNT_ID>.r2.cloudflarestorage.com
    aws_access_key_id=settings.s3_access_key_id,
    aws_secret_access_key=settings.s3_secret_access_key,
    region_name="auto",
    config=Config(connect_timeout=5, read_timeout=15, retries={"max_attempts": 3}),
)
```

   Khi `put_object`, gửi kèm `ContentType` và `CacheControl="public, max-age=31536000, immutable"`. Cache một năm là an toàn, vì tên file có UUID và không bao giờ dùng lại.

2. Dev và test chạy MinIO trong `docker-compose.yml` (`minio-init` tạo bucket `eventhub-media` và `eventhub-media-test`, cho đọc công khai). Không còn ghi đĩa, không còn `StaticFiles`: dev đi đúng đường code của production, chỉ khác cấu hình.
3. Viết lại `upload_poster` theo thứ tự này, để không giữ khoá dòng hay kết nối DB trong lúc chờ mạng:
   1. Kiểm tra chủ sở hữu và trạng thái, không khoá. `await session.commit()` để trả kết nối.
   2. Đọc file, kiểm tra dung lượng và loại ảnh.
   3. Đẩy lên R2.
   4. Ghi `poster_url` bằng UPDATE có điều kiện trạng thái, như code hiện tại từ [1.11](#111-không-thêm-hay-xoá-show-khi-sự-kiện-đang-được-gửi-duyệt). Không có dòng nào khớp thì xoá file vừa đẩy và trả 409. Có thì commit.
   5. Xoá poster cũ.
4. R2 lỗi thì trả 503 `SERVICE_UNAVAILABLE`, dữ liệu không đổi.
5. Thêm `S3_*` và `MEDIA_BASE_URL` vào danh sách bắt buộc ở production. `PUBLIC_BASE_URL` không còn dùng cho poster.

Chưa có dữ liệu thật nên không cần chuyển poster cũ.

**Kiểm tra.**
- [x] Test với client giả: `put_object` được gọi với đúng `ContentType` và `CacheControl`; thay poster thì `delete_object` được gọi với key cũ, **sau** khi commit.
- [x] Test client báo lỗi: API trả 503, `poster_url` trong DB không đổi.
- [x] Test sự kiện bị gửi duyệt trong lúc đang đẩy ảnh: trả 409, file vừa đẩy bị xoá.
- [x] Trên staging: upload một ảnh, rồi chạy hai lần:

```bash
curl -sI https://eventhub-media-staging.<domain>/posters/<tên file> | grep -iE 'HTTP|cache-control|cf-cache-status|content-type'
```

   Lần hai phải có `cf-cache-status: HIT`.
  - 24/12/2026: **đạt.** Upload qua API trên staging, khởi động lại cả bốn API: ảnh còn nguyên. Qua tên miền ảnh: đúng từng byte, đúng `Content-Type` và `Cache-Control`; lần một `MISS`, lần hai và ba `HIT`.
  - **Lỗi tìm thấy cùng ngày:** mọi poster trên staging hỏng, vì `MEDIA_BASE_URL` ghi `media-staging.<domain>`, còn tên miền nối vào bucket là `eventhub-media-staging.<domain>`. Upload vẫn trả 200, vì API không bao giờ đọc lại ảnh qua tên miền đó. Đặt biến này thì chép đúng tên trong **R2 → bucket → Settings → Custom Domains**, rồi upload một ảnh và mở thử. Đổi tên miền sau này thì `poster_url` đã lưu vẫn giữ tên cũ.
  - 19/12/2026: chưa có máy chủ staging, nên chạy `save_public` từ máy dev với token và bucket staging. Ảnh xem được qua tên miền riêng, đúng `Content-Type` và `Cache-Control`; lần một `MISS`, lần hai và ba `HIT`; `delete_public` xoá được. Token staging nhận `AccessDenied` ở bucket production. Còn upload qua API khi có máy chủ.

**Đạt khi** poster hiện đúng ở staging sau khi khởi động lại cả hai container API.

### 3.2 Email tiếng Việt qua outbox và Resend

🔴 · 3 ngày · sau 1.4, 1.5

**Vì sao.** Email đặt lại mật khẩu gửi lỗi thì mất luôn, khách không biết (#15). Link trong email trỏ tới trang chưa tồn tại (#16). Email đang là tiếng Anh, chỉ có chữ. Chưa có dịch vụ gửi mail thật.

**Cần có.** Tài khoản Resend, tên miền.

**Cách làm, phần 1: mọi email đi qua outbox.**

1. Thêm loại sự kiện và hàm xử lý trong `app/ticketing/router.py`, dùng lại vòng lặp `send_emails`:

| Loại sự kiện | Khi nào | Nội dung |
| --- | --- | --- |
| `TicketsIssued` (đã có) | Phát vé xong | Vé kèm QR |
| `PasswordResetRequested` | Khách quên mật khẩu | Link có hạn 30 phút |
| `EmailVerificationRequested` | Đăng ký, hoặc bấm gửi lại | Link có hạn 24 giờ ([3.3](#33-xác-minh-email)) |
| `MoneyToReturn` | Đơn cần hoàn tiền, hoặc khách chuyển dư | Số tiền, lý do, việc khách cần làm ([3.8](#38-báo-khách-khi-tiền-có-vấn-đề)) |
| `OrderRefunded` | Admin đánh dấu đã hoàn | Xác nhận |
| `ShowChanged` | Admin đổi giờ show đã bán vé | Giờ cũ, giờ mới; gửi cả khách mua và khách mời ([3.12](#312-huỷ-show-và-đổi-giờ-diễn)). Huỷ show dùng `MoneyToReturn`, lý do `SHOW_CANCELLED` |

2. Payload **không được chứa token đặt lại mật khẩu**, vì outbox nằm trong DB dạng chữ thường. Payload chỉ có `user_id`. Hàm xử lý tạo token, lưu hash, rồi gửi email. Thử lại thì tạo token mới; token cũ chưa dùng tự hết hạn.
3. Tăng `MAX_ATTEMPTS` từ 10 lên 15. Mười lần chỉ kéo dài khoảng 17 phút, không qua được một sự cố dài của nhà cung cấp. Mười lăm lần là khoảng 4 giờ.

**Phần 2: mẫu email.**

4. Mẫu nằm ở `app/templates/email/<tên>.html` và `<tên>.txt`, dùng Jinja2 (đã có sẵn cùng `fastapi[standard]`). **Bật autoescape**, vì tiêu đề sự kiện do organizer nhập sẽ nằm trong HTML.
5. Hàm `render(name: str, **context) -> Email`, với `Email` gồm `subject`, `html`, `text`. Giờ và tiền theo kiểu Việt Nam: `20:00 Thứ Bảy, 19/12/2026`, `2.500.000đ`.
6. QR vé gắn thẳng vào nội dung bằng `cid:` và vẫn đính kèm file PNG, vì một số ứng dụng mail chặn ảnh.
7. `FRONTEND_URL` là gốc của mọi link trong email. Bỏ hẳn `PUBLIC_BASE_URL`.

**Phần 3: Resend.**

8. Trong Resend: thêm tên miền **phụ** `mail.<domain>`, vùng Tokyo. Dùng tên miền phụ để nếu email bị đánh giá xấu thì tên miền chính không bị ảnh hưởng.
9. Chép các bản ghi DNS mà Resend đưa ra (SPF, DKIM, MX cho thư trả về) vào Cloudflare, để chế độ "DNS only". Thêm DMARC: `_dmarc.mail.<domain>` TXT `v=DMARC1; p=none; rua=mailto:<email của bạn>`. Sau hai tuần không có báo cáo lạ thì đổi `p=none` thành `p=quarantine`.
10. Tạo API key quyền chỉ gửi, chỉ cho tên miền này. Cấu hình production:

```ini
SMTP_HOST=smtp.resend.com
SMTP_PORT=587
SMTP_USER=resend
SMTP_PASSWORD=re_...
MAIL_FROM=EventHub <ve@mail.<domain>>
SUPPORT_EMAIL=hotro@<domain>
```

`mail.<domain>` chỉ gửi, không nhận thư. `SUPPORT_EMAIL` là hộp thư có người đọc: email nào cũng ghi nó ở `Reply-To`, vì khách được hoàn tiền trả lời kèm số tài khoản. Cách miễn phí: Cloudflare → Email → Email Routing, chuyển `hotro@<domain>` về hộp thư của bạn. Bật Email Routing là thêm bản ghi MX cho cả `<domain>`, nên xem tên miền đang nhận thư ở đâu trước.

11. Chống gửi trùng khi worker chết giữa chừng (#141): `send_email` nhận thêm `idempotency_key`, gắn vào header `Resend-Idempotency-Key`. Dùng `outbox-<id sự kiện>`; riêng email đặt lại mật khẩu dùng `outbox-<id>-<lần thử>`, vì nội dung mỗi lần một khác và Resend từ chối cùng khoá với nội dung khác. Resend nhớ khoá trong 24 giờ.
12. Giới hạn tốc độ của Resend là 10 email mỗi giây cho cả tài khoản. `EMAIL_SENDERS = 4`, mỗi email mất vài trăm mili giây, nên gần chạm mức này. Vượt thì outbox tự thử lại.

**Phần 4: thư bị trả về (#142).**

13. `POST /api/v1/webhooks/resend`, kiểm tra chữ ký theo chuẩn Svix. Đoạn này đã chạy đúng với dữ liệu mẫu trong tài liệu Svix:

```python
def _verify_svix(secret: str, headers: Headers, body: bytes) -> bool:
    msg_id, ts = headers.get("svix-id", ""), headers.get("svix-timestamp", "")
    if not (ts.isdecimal() and abs(time.time() - int(ts)) <= SIGNATURE_MAX_AGE):
        return False
    key = base64.b64decode(secret.removeprefix("whsec_"))
    want = base64.b64encode(hmac.new(key, f"{msg_id}.{ts}.".encode() + body, hashlib.sha256).digest())
    sent = headers.get("svix-signature", "").split()  # several while a secret is being rotated
    return any(hmac.compare_digest(want, s.removeprefix("v1,").encode()) for s in sent)
```

14. Gặp `email.bounced` loại `Permanent`, `email.complained` hoặc `email.suppressed`: ghi `users.email_undeliverable_at`. `GET /me` trả thêm `email_undeliverable`, để frontend nhắc khách sửa email và xem vé trong ứng dụng.

**Kiểm tra.**
- [x] Test mỗi loại sự kiện: tạo đúng một email, có cả bản HTML và bản chữ. `test_no_email_is_sent_inside_a_transaction` gửi đủ 11 loại, mỗi loại một lần; `render()` luôn dựng cả hai bản.
- [x] Test tiêu đề sự kiện `<script>alert(1)</script>`: HTML chứa `&lt;script&gt;` (`test_event_title_cannot_inject_html_into_an_email`).
- [x] Test quên mật khẩu khi SMTP lỗi một lần: lần hai gửi được, link trong email dùng được. Bảng `outbox` không chứa token (`test_reset_email_survives_a_mail_server_failure`).
- [x] Test chữ ký Svix, dùng dữ liệu mẫu trong tài liệu và giả lập thời gian (`test_svix_signature_matches_svixs_documented_example`, `test_resend_webhook_needs_a_fresh_valid_signature`).
- [x] Ở dev: mua một vé, mở `http://localhost:8025`, xem email trên khổ điện thoại. Ngày 24/12/2026, khổ 390 px: chữ không tràn, hai mã QR hiện đủ, kèm tên ghế, hạng vé và giá.
- [x] Ở staging: gửi tới địa chỉ do https://www.mail-tester.com cấp, đạt từ 9/10. Gửi tới một hộp Gmail thật: thư vào hộp chính, mục "Hiển thị thư gốc" ghi SPF, DKIM và DMARC đều `PASS`.
  - 19/12/2026: gửi bằng `send_email` từ máy dev, dùng khoá và tên miền gửi của staging. mail-tester 10/10; thư vào hộp chính của Gmail, cả ba đều `PASS`. Resend cấp một CNAME `send` tới hạ tầng Forge của họ thay cho MX và TXT; phải để "DNS only". Từ 02/01/2027, báo cáo không có gì lạ thì đổi `p=none` thành `p=quarantine`.
- [x] Ở staging: gửi tới `bounced@resend.dev`, sau ít giây `GET /me` của tài khoản đó trả `email_undeliverable: true`.
  - 24/12/2026: đạt. Tài khoản được tạo thẳng trong DB, vì đăng ký cần token Turnstile. Email xác minh đi qua Resend thật, webhook `email.bounced` về với chữ ký đúng (204), và `GET /me` đổi từ `false` sang `true` sau 8 giây.

**Đạt khi** mọi mục trên đúng. Đổi #15, #16, #141, #142 thành ✅.

### 3.3 Xác minh email

🔴 · 1 ngày · sau 3.2

**Vì sao.** Vé gửi tới email này. Gõ sai một chữ là khách mất vé. Email chưa xác minh cũng khiến việc tạo hàng loạt tài khoản để vượt giới hạn 8 vé rất rẻ (#83, #84).

**Cách làm.**
1. Migration: `users.email_verified_at timestamptz NULL`. Tài khoản đã có thì điền `now()`.
2. Token là JWT ký bằng khoá riêng `jwt_secret + ":verify-email"`, gồm `sub`, `email`, `exp` 24 giờ. Không cần bảng, vì xác minh hai lần không gây hại.
3. API:

| Endpoint | Hành vi |
| --- | --- |
| `POST /auth/register` | Tạo tài khoản và sự kiện `EmailVerificationRequested` trong cùng transaction |
| `POST /auth/verify-email` `{token}` | 204. Sai hoặc hết hạn: 422 `INVALID_VERIFICATION_TOKEN`. Email trong token phải trùng email hiện tại của user |
| `POST /auth/verify-email/resend` | Cần đăng nhập. 202. Tối đa 3 lần mỗi giờ |

4. `POST /shows/{id}/queue` và `POST /holds` trả 403 `EMAIL_NOT_VERIFIED` nếu chưa xác minh. Chặn ngay ở cửa hàng chờ, để khách không chờ 20 phút rồi mới biết.
5. `GET /me` trả thêm `email_verified`.

**Kiểm tra.**
- [x] Test: đăng ký xong, giữ ghế bị 403; xác minh xong thì giữ được, dùng ngay token đăng nhập cũ.
- [x] Test: token của người khác, token hết hạn, token đăng nhập dùng làm token xác minh đều bị từ chối.
- [x] `make_user` trong `conftest.py` tạo user đã xác minh, để test cũ không phải sửa.

**Đạt khi** test đạt, và `api.md` có ba endpoint cùng hai mã lỗi mới.

**Đổi email (19/12/2026).** `POST /me/email` cần mật khẩu hiện tại và gửi link tới địa chỉ mới; `POST /auth/change-email/confirm` mới thật sự đổi. Test ở `tests/test_email_change.py`. Chi tiết:
- Token ghi **lúc khách yêu cầu**, không phải lúc gửi email. Đổi mật khẩu, đặt lại mật khẩu hay đăng xuất mọi nơi sau thời điểm đó thì link hết hiệu lực. Nếu không, kẻ từng biết mật khẩu yêu cầu đổi email trước rồi vẫn chiếm được tài khoản sau khi chủ đã đổi mật khẩu.
- Đổi xong thì mọi link đặt lại mật khẩu đã gửi tới địa chỉ cũ cũng hết hiệu lực.
- Địa chỉ cũ được báo, trừ khi nó đang bị trả thư hoặc chưa từng xác minh, vì khi đó rất có thể là địa chỉ gõ nhầm của người khác.
- Frontend cần trang `/change-email#token=...`, gọi endpoint xác nhận khi khách bấm nút.

### 3.4 CAPTCHA khi đăng ký

🔴 · 0,5 ngày

**Vì sao.** Giới hạn 30 tài khoản mỗi IP mỗi giờ bị vượt qua dễ dàng bằng nhiều IP (#83, S7).

**Cần có.** Cloudflare → Turnstile → tạo widget, khai báo tên miền frontend. Nhận **site key** (công khai, `TURNSTILE_SITE_KEY`) và **secret key** (`TURNSTILE_SECRET_KEY`). Trang web hỏi API lấy site key (`GET /config`), nên một bản build chạy được ở mọi môi trường.

**Cách làm.**
1. File mới `app/captcha.py`:

```python
async def verify_captcha(token: str, ip: str | None, action: str) -> None:
    """Raises 403 CAPTCHA_FAILED unless Cloudflare accepts the token for this action, or
    503 CAPTCHA_UNAVAILABLE when Cloudflare cannot tell."""
```

   - Gọi `POST https://challenges.cloudflare.com/turnstile/v0/siteverify` với `secret`, `response`, `remoteip` và một `idempotency_key` (UUID). Hết giờ sau 3 giây, thử lại một lần với **cùng** `idempotency_key`.
   - Token rỗng hoặc dài hơn 2.048 ký tự: từ chối ngay, không gọi Cloudflare.
   - Kiểm tra cả ba: `success`, `action` đúng với thao tác, `hostname` đúng tên miền của `FRONTEND_URL`. Thiếu hai cái sau thì token lấy từ trang khác vẫn dùng được.
   - Chỉ ba mã lỗi là do khách: `missing-input-response`, `invalid-input-response`, `timeout-or-duplicate`. Mã khác là lỗi của Cloudflare hoặc của mình, ví dụ khoá bí mật sai trả HTTP 400 `invalid-input-secret`: ghi log mức `ERROR` và trả 503, không báo khách là CAPTCHA sai.
2. Gọi trong `register` và `request_password_reset`, **sau** `rate_limit`. Giới hạn tần suất rẻ hơn một lần gọi mạng. Riêng giới hạn theo email của `request_password_reset` đặt **sau** CAPTCHA, để bot không dùng hết lượt của chủ tài khoản. Widget ở frontend đặt `action` là `register` và `password-reset`.
3. Frontend gửi token trong header `Captcha-Token`. Thêm header này vào danh sách CORS.
4. `TURNSTILE_SECRET_KEY` trống thì bỏ qua kiểm tra, chỉ dùng ở dev. Ở production thì biến này bắt buộc, **và** phải từ chối giá trị bắt đầu bằng `1x`, `2x`, `3x`: đó là khoá thử của Cloudflare, khoá `1x...` luôn chấp nhận mọi token. Ở dev cũng để trống chứ không dùng khoá thử: chúng trả `hostname` là `example.com` và không có `action`, nên luôn bị từ chối.
5. Cloudflare không trả lời thì **từ chối đăng ký** (503). Người đã có tài khoản vẫn mua vé bình thường, nên chặn tạm là an toàn hơn mở cửa cho bot.

**Kiểm tra.** Ba khoá thử đã được gọi thật và cho đúng kết quả này:

```bash
for k in 1x 2x 3x; do curl -s https://challenges.cloudflare.com/turnstile/v0/siteverify \
  -d "secret=${k}0000000000000000000000000000000AA" -d 'response=XXXX.DUMMY.TOKEN.XXXX' | jq -c '[.success, ."error-codes"]'; done
# [true,[]]   [false,["invalid-input-response"]]   [false,["timeout-or-duplicate"]]
```

- [x] Test với `_siteverify` giả: thành công, thất bại, sai `action`, sai `hostname`, hết giờ.
- [x] Test cấu hình: `APP_ENV=production` với khoá `1x...` không khởi động được.
- [ ] Ở staging: `curl` đăng ký không có token nhận 403 (đạt ngày 24/12/2026: `CAPTCHA_FAILED`, không tài khoản nào được tạo); đăng ký từ frontend thành công.

**Đạt khi** mọi mục trên đúng.

### 3.5 Phiên đăng nhập dài và thu hồi được

🔴 🧪 · 0,5 ngày

**Vì sao.** Token sống 1 giờ. Khách chờ hàng 25 phút rồi chọn ghế, rất dễ hết phiên đúng lúc trả tiền (#22). Phiên ngắn cũng dồn mọi lượt đăng nhập vào sát giờ mở bán (S6). Ngược lại, đổi mật khẩu vì bị lộ thì token cũ của kẻ gian vẫn dùng được (#17).

**Cách làm.** Token dài hơn, nhưng thu hồi được ngay. Hàm `get_optional_user` đã đọc user từ DB ở mỗi request, nên kiểm tra thêm một cột không tốn gì.

1. Migration: `users.tokens_valid_after timestamptz NULL`.
2. Trong `get_optional_user`, sau khi đọc user: nếu `iat` của token nhỏ hơn `tokens_valid_after` thì coi như chưa đăng nhập.
3. Ghi `tokens_valid_after` bằng `datetime.now(UTC)` của app, và ghi `iat` tới micro giây thay vì số giây nguyên PyJWT mặc định. Làm tròn xuống giây như dự định ban đầu thì `logout-all` không đăng xuất được token cấp trong cùng giây đó.
4. API:

| Endpoint | Hành vi |
| --- | --- |
| `POST /me/password` `{current_password, new_password}` | Đổi mật khẩu, đăng xuất mọi thiết bị khác, trả token mới cho thiết bị này. Giới hạn 10 lần mỗi 15 phút |
| `POST /auth/logout-all` | 204. Đăng xuất mọi thiết bị, kể cả thiết bị này |
| `POST /auth/password-reset/confirm` (đã có) | Thêm: đăng xuất mọi thiết bị |

5. `JWT_EXPIRES_SECONDS=604800` (7 ngày) cho khách. Thêm `JWT_STAFF_EXPIRES_SECONDS=43200` (12 giờ) cho organizer và admin.

**Kiểm tra.**
- [x] `test_password_change_ends_every_other_session`: token cũ bị 401, token mới dùng được, `logout-all` làm token mới cũng bị 401.

**Đạt khi** test đạt. Đổi #17, #22 thành ✅.

**20/12/2026:** link đặt lại mật khẩu cũng theo `tokens_valid_after` (`test_securing_the_account_ends_reset_links_sent_before`). Trước đó, link gửi trước khi đổi mật khẩu vẫn dùng được tới hết 30 phút. Điều kiện nằm trong lệnh `UPDATE users`, nên đổi mật khẩu đúng lúc link đang được dùng thì lần đổi đó thắng (`test_a_password_change_wins_over_a_reset_link_in_use`).

### 3.6 Điều khoản và đồng ý xử lý dữ liệu

🔴 · 0,25 ngày

**Vì sao.** Luật Bảo vệ dữ liệu cá nhân có hiệu lực từ 01/01/2026 yêu cầu sự đồng ý phải rõ ràng, chứng minh được, có lưu thời điểm và nội dung, và không được đánh dấu sẵn.

**Cách làm.**
1. Migration: `users.terms_version text NULL`, `users.terms_accepted_at timestamptz NULL`.
2. `RegisterIn` thêm `terms_version: str`, phải bằng `settings.terms_version`, không thì 422.
3. Khi điều khoản đổi: `GET /me` trả `terms_outdated: true`, và `POST /me/terms` ghi nhận lần đồng ý mới.
4. Nội dung điều khoản và chính sách dữ liệu do luật sư soạn ([7.2](#72-pháp-lý-và-kế-toán)), nằm ở trang web (`/terms`). Giữ lại mọi phiên bản cũ.

**Kiểm tra.** Test đăng ký thiếu hoặc sai phiên bản nhận 422; đăng ký đúng thì DB có cả hai cột.

**Đạt khi** mọi tài khoản mới đều có bằng chứng đồng ý.

**Kết quả (19/12/2026).** Bước 1 tới 3 xong. Test: `test_registering_records_which_terms_were_accepted_and_when`, `test_new_terms_must_be_accepted_again`. Chi tiết:
- `TERMS_VERSION` bắt buộc ở production; giá trị `dev` bị từ chối, để không ai lỡ chạy thật với điều khoản giả.
- Phiên bản được kiểm tra **trước** CAPTCHA, vì token CAPTCHA chỉ dùng được một lần.
- Một trang mở từ lâu gửi phiên bản cũ thì nhận 422, cả khi đăng ký lẫn khi đồng ý lại.
- `terms_outdated` chỉ để frontend nhắc khách, không chặn việc mua vé. DB chỉ giữ lần đồng ý mới nhất; nếu luật sư yêu cầu giữ lịch sử thì cần thêm một bảng.

### 3.7 Khách tự huỷ đơn chưa trả tiền

🟡 🧪 · 0,25 ngày

**Vì sao.** Bấm thanh toán rồi muốn đổi ghế thì khách bị kẹt tới 11 phút (#80).

**Cách làm.** `POST /orders/{id}/cancel` cho chủ đơn:
1. Khoá dòng đơn bằng `with_for_update()`. Không phải đơn của mình thì 404; không còn `PENDING` thì 409 `INVALID_STATE`.
2. Đã nhận một phần tiền thì `_release(session, order, "NEEDS_REVIEW")`, chưa nhận gì thì `"EXPIRED"`.
3. Tiền tới sau khi huỷ đi theo luồng chuyển khoản muộn có sẵn, không cần code mới.

**Kiểm tra.**
- [x] `test_cancelled_order_gives_the_seats_back_at_once`: ghế trống lại ngay, khách giữ được ghế khác ngay.
- [x] `test_cancelling_a_partly_paid_order_asks_for_a_refund`: đơn thành `NEEDS_REVIEW`.
- [x] `test_cancel_and_payment_at_the_same_moment`: huỷ và thanh toán cùng lúc, 5 lần. Ghế còn trống nên đơn luôn kết thúc ở `PAID`, và ghế luôn là `SOLD`.

**Đạt khi** test đạt, `flows.md` mục 3 và `api.md` đã cập nhật.

### 3.8 Báo khách khi tiền có vấn đề

🔴 · 1,5 ngày · sau 3.2

> **Đã làm ngày 16/12/2026:** bước 1, bước 2, và email `OrderRefunded` ở bước 5. `reason` là `EXPIRED_SHORT`, `AMOUNT_MISMATCH`, `NEEDS_REFUND`, `DUPLICATE_PAYMENT` hoặc `OVERPAID`. `DUPLICATE_PAYMENT` cũng được ghi khi admin `apply` một giao dịch vào đơn đã chốt. Email đi qua SMTP hiện có, bằng tiếng Anh như email vé; [3.2](#32-email-tiếng-việt-qua-outbox-và-resend) sẽ chuyển sang tiếng Việt.
>
> **Chưa làm, chờ hỏi luật:** bước 3, 4, 6 và `refund_account` ở bước 5. Trong lúc chờ, email `MoneyToReturn` đề nghị khách trả lời kèm số tài khoản, và hệ thống không lưu gì.

**Vì sao.** Khách đã chuyển tiền mà đơn rơi vào `NEEDS_REFUND` thì không nhận được thông báo nào (#121). SePay chỉ báo tiền vào, không cho biết tài khoản người gửi, nên admin muốn hoàn phải tự đi hỏi số tài khoản (#136).

**Cách làm.**
1. Thêm sự kiện outbox `MoneyToReturn` `{order_id, amount, reason}` ở đúng những chỗ tiền cần trả lại: `_release(..., "NEEDS_REVIEW")`; ba nhánh `NEEDS_REFUND` và nhánh `AMOUNT_MISMATCH` trong `confirm_payment`; kết quả `DUPLICATE_PAYMENT` và `OVERPAID` trong `record_payment`. Ghi trong cùng transaction.
2. Đơn hết hạn mà chưa nhận đồng nào thì không gửi email.
3. Bảng `refund_accounts`: `order_id` (khoá chính), `bank_code`, `account_number`, `account_name`, `created_at`.
4. `PUT /orders/{id}/refund-account` cho chủ đơn, chỉ khi đơn có tiền cần trả. Email `MoneyToReturn` dẫn tới trang nhập thông tin này.
5. `AdminOrderOut` trả thêm `refund_account`. Admin chuyển khoản tay với nội dung `HOAN <mã đơn>`, rồi gọi `POST /admin/orders/{id}/refund` kèm mã giao dịch ngân hàng trong `note`. Hệ thống gửi `OrderRefunded`.
6. Worker thêm một việc mỗi ngày: xoá `refund_accounts` của đơn đã `REFUNDED` quá 30 ngày.

**Chú ý pháp lý.** Nghị định 356/2025 xếp thông tin tài khoản ngân hàng vào dữ liệu cá nhân **nhạy cảm**. Việc lưu nó có thể làm doanh nghiệp nhỏ mất quyền miễn trừ một số nghĩa vụ. Hỏi luật sư trước khi bật tính năng này ([7.2](#72-pháp-lý-và-kế-toán)).

**Kiểm tra.**
- [x] Test từng nhánh ở mục 1: có đúng một sự kiện `MoneyToReturn` với đúng số tiền. Đơn `OVERPAID` chỉ ghi phần dư (`test_money_to_return_is_announced_once_per_flagged_amount`). Email đi qua `worker.send_emails` (`test_customer_is_emailed_the_money_to_return_then_its_refund`).
- [ ] Test quyền: người khác nhập tài khoản hoàn tiền nhận 404; đơn `PAID` bình thường nhận 409.
- [ ] Ở staging: chuyển thiếu, để hết hạn, nhận email, nhập tài khoản, admin thấy, đánh dấu hoàn, nhận email xác nhận.

**Đạt khi** không còn đường nào mà tiền của khách bị giữ lại trong im lặng.

### 3.9 Công cụ hỗ trợ khách cho admin

🔴 · 1,5 ngày · sau 1.8

**Vì sao.** Câu hỏi phổ biến nhất sẽ là "tôi chuyển tiền rồi mà chưa có vé". Trước đây admin **không tìm được** đơn theo mã hay email, vì `GET /admin/orders` chỉ liệt kê đơn bị gắn cờ. Cũng không tìm được ID của một user để cấp quyền organizer, và không gửi lại được email thất bại (#140).

**Cách làm.**

| Endpoint | Việc |
| --- | --- |
| `GET /admin/users?email=` | Tìm theo phần đầu email, không phân biệt hoa thường. **Đã làm**, trả tối đa 20 user |
| `GET /admin/orders?reference=&email=&status=` | **Đã làm.** Mở rộng endpoint đã có. Có `reference` hoặc `email` thì trả đơn ở mọi trạng thái, và `status` lọc thêm. Không truyền gì thì vẫn trả đơn bị gắn cờ như cũ. Truyền một `status` khác hai trạng thái gắn cờ mà không kèm `reference` hay `email` thì trả 422, vì truy vấn đó phải đọc cả bảng |
| `GET /admin/orders/{id}` | **Đã làm.** Một đơn kèm khách, ghế, vé, **mọi** giao dịch và sự kiện outbox liên quan (sự kiện đã xử lý chỉ giữ 90 ngày, xem [6.5](#65-các-điểm-chưa-tối-ưu-còn-lại)) |
| `POST /admin/orders/{id}/resend-tickets` | **Đã làm.** Tạo lại sự kiện `TicketsIssued`. Vé chưa phát xong thì 409, nếu không email sẽ không có vé nào |
| `POST /orders/{id}/resend-tickets` | **Đã làm.** Như trên, cho chủ đơn, tối đa 3 lần mỗi giờ cho mỗi đơn |
| `POST /admin/orders/{id}/cancel` | **Đã làm (24/12/2026).** Huỷ một đơn `PAID` kèm ghi chú: xoá vé, mở bán lại ghế, đơn sang `NEEDS_REFUND` và khách nhận email số tiền được hoàn. Trước đó phải sửa thẳng trong database, hoặc huỷ cả show. Đơn có vé đã quét thì 409 |
| `GET /admin/outbox?failed=true` | **Đã làm.** Sự kiện đã bỏ cuộc, kèm `last_error`. Luôn chỉ trả sự kiện đã bỏ cuộc, nên không cần truyền `failed` |
| `POST /admin/outbox/{id}/retry` | **Đã làm.** Đặt lại `attempts = 0`, `failed_at = NULL` |

Mọi `POST` đều gọi `audit(...)`. Cần index mới cho tìm email theo phần đầu: `CREATE INDEX ix_users_email_prefix ON users (lower(email) text_pattern_ops)`. Câu tìm phải sắp xếp bằng `USING ~<~`; với `ORDER BY` thường, Postgres bỏ qua index này và duyệt cả bảng user (17 ms so với 0,03 ms trên 100.000 user). Thêm hai index cho `outbox`: theo `aggregate_id`, và theo `failed_at` của các sự kiện đã bỏ cuộc.

**Kiểm tra.**
- [x] Test từng endpoint: đúng kết quả, khách thường nhận 403. Hai endpoint tìm kiếm đã có test trong `tests/test_admin.py`.
- [x] `EXPLAIN` câu tìm user dùng `ix_users_email_prefix`.
- [x] Huỷ một đơn `PAID`: vé cũ quét ra 404, ghế bán lại được cho cả chính khách đó, số tiền hoàn đúng khi khách chuyển dư, chuyển hai lần hoặc được chấp nhận thiếu. Huỷ đúng lúc worker đang phát vé cho đơn đó thì không vé nào còn lại, ai tới trước cũng vậy (`test_a_cancelled_order_never_keeps_tickets_issued_at_that_moment`).
- [ ] Diễn thử: cho một người khác đóng vai khách gọi tới, chỉ đọc mã `EVH...`. Bạn trả lời được "đơn đang ở đâu" trong 30 giây mà không mở `psql`.

**Đạt khi** phép diễn thử đạt. #140 thành ✅ khi có thêm cảnh báo ([5.5](#55-cảnh-báo)).

### 3.10 CORS và OpenAPI cho frontend

🔴 · 0,5 ngày · phần CORS đã 🧪

**Vì sao.** Trang ở tên miền khác gọi API thì trình duyệt chặn mọi request. `GET /shows/{id}/seats` chưa có kiểu trả về trong OpenAPI, nên không sinh được client tự động.

Trang web của EventHub gọi API ở chính tên miền của nó ([4.3](#43-nginx)) nên không cần CORS. CORS dành cho ứng dụng khác và cho `api.<domain>`.

**Cách làm.**
1. `app/main.py`:

```python
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "Admission-Token", "Captcha-Token"],
    expose_headers=["Retry-After", "X-Request-ID"],
    max_age=7200,
)
```

   `"*"` là cố ý. API không dùng cookie, nên một trang lạ không có token của khách thì chỉ nhận được đúng những gì `curl` nhận được. Giá trị cố định còn giúp bản cache ở Cloudflare dùng được cho mọi trang ([4.5](#45-cache-dữ-liệu-công-khai-ở-cdn)). Điều kiện đi kèm: **không bao giờ chuyển sang xác thực bằng cookie** mà không sửa lại chỗ này.

2. Thêm model `SeatMapOut` và khai báo `responses={200: {"model": SeatMapOut}}`. Cách này chỉ ảnh hưởng tài liệu, không làm chậm, vì hàm vẫn trả thẳng JSON đã dựng.
3. CI xuất `openapi.json` thành artifact. Job `web` sinh lại `web/src/api/schema.d.ts` từ file đó và đỏ nếu nó khác bản trong repo, nên không ai đổi được API mà quên trang web.

**Trang tối thiểu mà frontend phải có:**

| Trang | Gọi tới |
| --- | --- |
| Danh sách show, trang sự kiện | `GET /shows`, `GET /events/{id}` |
| Đăng ký (có Turnstile, ô đồng ý điều khoản **không** đánh dấu sẵn), đăng nhập | `/auth/register`, `/auth/token` |
| `/verify-email`, `/reset-password` | Nhận `token` từ link trong email |
| Hàng chờ | `POST /shows/{id}/queue`, rồi poll đúng theo `poll_after_ms` |
| Chọn ghế, giữ ghế, đếm ngược | `/shows/{id}/seats`, `/holds` |
| Thanh toán: QR, số tiền còn thiếu, nút huỷ | `/orders`, `/orders/{id}` |
| Vé của tôi, nhập tài khoản nhận hoàn tiền | `/me/tickets`, `/orders/{id}/refund-account` |
| Organizer: tạo sự kiện, doanh thu | `/events`, `/shows/{id}/revenue` |
| Soát vé, dùng camera | `/check-ins` |
| Admin, ở tên miền riêng sau Cloudflare Access | `/admin/*` |

**Kiểm tra.**
- [x] `test_browsers_may_call_the_api_from_any_origin`: request `OPTIONS` được phép, `Access-Control-Allow-Origin` là `*`, **không** có `Access-Control-Allow-Credentials`.
- [ ] Từ một trang ở tên miền bất kỳ, mở console trình duyệt và `fetch` danh sách show thành công.
- [x] 20/12/2026, Chrome trên máy dev: trang ở origin khác đọc được mã lỗi và `X-Request-ID` của lỗi 500, và của 413, 503 do nginx tự trả (cả `Retry-After`). Trước đó lỗi 500 được tạo bên ngoài `CORSMiddleware` nên không có header CORS, frontend chỉ thấy `TypeError: Failed to fetch`.

**Đạt khi** trang web chạy trọn luồng mua vé ở staging.

**Kết quả (24/12/2026).** Trang web có đủ các trang ở bảng trên, trừ trang nhập tài khoản nhận hoàn tiền: API chưa có endpoint đó ([3.8](#38-báo-khách-khi-tiền-có-vấn-đề)). Job `e2e` của CI dựng `compose.prod.yml` với image thật, nginx, và user chỉ đọc ghi dữ liệu, rồi mua vé, bán vé, soát vé và duyệt sự kiện bằng Chrome, ở cỡ máy tính và cỡ điện thoại.

### 3.11 Tài khoản soát vé

🟡 · 1 ngày

**Vì sao.** Nhân viên soát vé phải dùng chung mật khẩu của organizer, tức là thấy cả doanh thu và sửa được sự kiện (#154).

**Cách làm.**
1. Bảng `event_staff (event_id, user_id)`, khoá chính gồm cả hai.
2. `POST /events/{id}/staff` `{email}`, `GET`, `DELETE`. Người được thêm phải có tài khoản đã xác minh. Không cần role mới.
3. `POST /check-ins` cho phép chủ sự kiện **hoặc** người trong `event_staff` của đúng sự kiện đó.
4. `GET /me/gate-shows`: các show mà tôi được soát vé, bắt đầu trong khoảng từ 12 giờ trước tới 24 giờ tới. Không tính theo ngày dương lịch: show 00:30 mở cổng từ tối hôm trước.
5. `GET /shows/{id}/check-ins/summary`: đã vào bao nhiêu trên tổng số, theo hạng vé.

**Kiểm tra.** Test: nhân viên soát được vé của sự kiện mình, bị 403 ở sự kiện khác và ở `/revenue`; bị gỡ khỏi danh sách thì mất quyền ngay.

**Đạt khi** test đạt, và hai điện thoại soát cùng lúc ở staging cho kết quả đúng.

**Cập nhật (24/12/2026): khung giờ, người quét, hoàn tác.** Trước đó vé quét được ngay từ lúc mua, nên thử máy quét bằng vé thật là khách bị chặn ở cổng, và không biết ai đã quét.
- Chỉ quét được từ 6 giờ trước tới 12 giờ sau giờ diễn. Ngoài khoảng đó: `valid: false` với `TOO_EARLY` hoặc `TOO_LATE`, vé vẫn chưa bị dùng. **Muốn thử máy quét trước ngày diễn** thì dùng một show thử có giờ diễn trong ngày.
- Cột mới `tickets.checked_in_by`. Admin thấy email người quét ở `GET /admin/orders/{id}`. Migration thêm cột và khoá ngoại trong một câu lệnh, nên Postgres không đọc bảng `tickets`: 0,9 ms với 500.000 vé, so với 32 ms khi tách làm hai.
- `POST /check-ins/undo` `{code}` cho chủ sự kiện. Nhân viên cổng không được dùng, vì ai hoàn tác được thì cho được hai người vào bằng một vé. Mỗi lần hoàn tác để lại một dòng trong `admin_actions` (`undo_check_in`).
- Test: `test_the_gate_scans_from_6_hours_before_the_show_to_12_hours_after`, `test_a_scan_records_who_made_it_and_the_organizer_can_undo_it`.

### 3.12 Huỷ show và đổi giờ diễn

🟡 · 3 ngày · sau 3.2, 3.8

**Vì sao.** Ca sĩ ốm thì không có cách nào huỷ (#53). Organizer đổi được giờ diễn của show đã bán vé mà không ai duyệt và không khách nào được báo (#49).

**Cách làm: huỷ show.**
1. Migration: `shows.cancelled_at`, `shows.cancel_reason`.
2. `POST /admin/shows/{id}/cancel` `{reason}`. Trong **một** transaction, theo thứ tự:
   1. `UPDATE shows SET cancelled_at = now() ... WHERE cancelled_at IS NULL`. Không đổi dòng nào thì 409.
   2. Đơn `PAID` và đơn `PENDING` đã nhận tiền → `NEEDS_REFUND`. Đơn `PENDING` chưa nhận tiền → `EXPIRED`.
   3. Lượt giữ `HELD` và `PAYING` → `EXPIRED`.
   4. `INSERT INTO outbox ... SELECT` một sự kiện `ShowCancelled` cho mỗi đơn cần hoàn tiền.
3. Các chỗ phải biết show đã huỷ:

| Chỗ | Hành vi |
| --- | --- |
| `GET /shows` | Không liệt kê |
| `GET /events/{id}` | Vẫn hiện, kèm `cancelled_at` |
| `POST /queue`, `/holds`, `/orders` | 409 `SHOW_CANCELLED` |
| `confirm_payment` | Mọi tiền tới đều thành `NEEDS_REFUND`, kể cả đơn còn `PENDING` |
| `POST /check-ins` | `valid: false`, `SHOW_CANCELLED` |
| `GET /me/tickets` | Hiện vé kèm trạng thái đã huỷ |

**Cách làm: đổi giờ.**

4. `PATCH /shows/{id}` của organizer bị chặn (409) khi show đã có đơn `PAID` mà đổi `starts_at`. Admin đổi được qua `PATCH /admin/shows/{id}`, và hệ thống gửi `ShowChanged` cho mọi người có vé.

**Kiểm tra.**
- [x] Test huỷ show có đủ bốn loại đơn: mỗi đơn về đúng trạng thái, số email bằng số đơn cần hoàn.
- [x] Test thanh toán tới đúng lúc đang huỷ: không có đơn nào kết thúc ở `PAID`. Bỏ khoá `FOR SHARE` trên show thì test hỏng 2/8 lần; có khoá, đạt 20/20.
- [x] Đo: huỷ show 5.000 đơn trên staging dưới 10 giây, không chạm `statement_timeout`.
  - 18/12/2026, máy dev: 5.000 đơn `PAID` mất 93 ms cho cả transaction (đã rollback).
  - 24/12/2026, staging: huỷ qua API một show của bài đo tải có 10.000 đơn `PAID` mất 0,33 giây, cả 10.000 đơn thành `NEEDS_REFUND`, `check.sql` toàn số 0.

**Đạt khi** test đạt, `flows.md` và `requirements.md` (Quyết định 1) đã cập nhật.

**Kết quả (18/12/2026).** Code, test và tài liệu xong. Khác kế hoạch hai chỗ:
- Email báo huỷ dùng lại sự kiện `MoneyToReturn` với lý do `SHOW_CANCELLED`, thay vì một sự kiện `ShowCancelled` mới: nội dung là "chúng tôi sẽ hoàn X đồng vì suất diễn đã bị huỷ", đúng như email đó đã nói. Số tiền là số khách đã chuyển, tối đa bằng tổng đơn, vì phần dư đã được báo riêng lúc đến (`OVERPAID`).
- Để huỷ show và tiền tới không chen nhau, mọi đường thanh toán (`_lock_order`) khoá `FOR SHARE` dòng show trước khi khoá đơn. Thứ tự khoá luôn là show rồi đơn, nên không deadlock.

**19/12/2026:** khách mời cũng nhận email khi show bị huỷ (`ShowCancelled`). Chưa làm: huỷ cả sự kiện một lần (admin huỷ từng show).

**20/12/2026:** sửa số tiền hoàn sau khi huỷ show (`test_every_dong_goes_back_exactly_once`). `amount_received` phía admin và email `OrderRefunded` không còn gồm phần dư `OVERPAID`, vốn được trả riêng theo giao dịch. Email báo huỷ không còn gồm giao dịch `DUPLICATE_PAYMENT`.

Cùng ngày: checkout cũng khoá `FOR SHARE` dòng show, như đường nhận tiền (`test_no_order_stays_open_when_its_show_is_cancelled_during_checkout`). Trước đó, khi thử 24 khách checkout gần như cùng lúc trên máy dev, 26 trên 40 lần huỷ show để lại đơn `PENDING` không bao giờ tự đóng.

Cùng ngày: khách đang trả tiền cũng được tính khi đổi giờ (`test_customers_still_paying_hear_that_their_show_moves`). Đơn `PENDING` hoặc `NEEDS_REVIEW` chặn organizer đổi `starts_at`, và nhận email `ShowChanged` khi admin đổi. Trước đó chỉ đơn `PAID` được tính, nên khách chuyển tiền cho giờ cũ mà nhận vé giờ mới, không được báo.

**21/12/2026:** đơn vừa trả tiền mà worker chưa kịp phát vé thì vẫn được phát vé sau khi show bị huỷ, hiện là vé đã huỷ, và không gửi email vé (`test_an_order_paid_just_before_its_show_is_cancelled_still_gets_its_tickets`). Trước đó worker bỏ qua đơn không còn `PAID`, nên ghế `SOLD` không có vé mãi mãi. `check.sql` báo "sold seats without a ticket" mỗi phút, tức cảnh báo "Dừng bán" kêu giả cho tới khi có người sửa tay.

### 3.13 Tự sinh QR chuyển khoản

🟡 · 0,5 ngày · phần thuật toán đã 🧪

**Vì sao.** Ảnh QR lấy từ `vietqr.app`. Dịch vụ đó sập thì không ai thanh toán được (#94, S9), và mỗi đơn để lộ số tiền cho bên thứ ba.

**Cách làm.** Sinh chuỗi theo chuẩn VietQR, trả trong `payment.qr_content`. Frontend tự vẽ QR từ chuỗi đó.

```python
def _tlv(tag: int, value: str) -> str:
    return f"{tag:02d}{len(value):02d}{value}"

def vietqr(bank_bin: str, account: str, amount: int, memo: str) -> str:
    """The text of a VietQR code (EMVCo) that fills in a transfer in any Vietnamese bank app."""
    receiver = _tlv(0, bank_bin) + _tlv(1, account)
    body = (
        _tlv(0, "01") + _tlv(1, "12")
        + _tlv(38, _tlv(0, "A000000727") + _tlv(1, receiver) + _tlv(2, "QRIBFTTA"))
        + _tlv(53, "704") + _tlv(54, str(amount)) + _tlv(58, "VN") + _tlv(62, _tlv(8, memo)) + "6304"
    )
    return f"{body}{binascii.crc_hqx(body.encode(), 0xFFFF):04X}"  # thư viện chuẩn có sẵn đúng loại CRC này
```

Biến mới `BANK_BIN`, mã 6 số của ngân hàng (MB là `970422`, BIDV là `970418`), phải cùng ngân hàng với `BANK_CODE`. Không có giá trị mặc định: để trống thì `qr_content` là `null`, còn điền sai thì tiền sang ngân hàng khác. `qr_url` đã bỏ, vì frontend tự vẽ mã.

**Kiểm tra.**
- [x] Test CRC: chuỗi mẫu của NAPAS `00020101021238570010A00000072701270006970403011300110123456780208QRIBFTTA530370454061800005802VN62340107NPS68690819thanh toan don hang6304` phải cho CRC `2E2E`.
- [x] Chuỗi sinh ra trùng từng ký tự với chuỗi giải mã từ ảnh của `vietqr.app` cho cùng một giao dịch.
- [x] **Bắt buộc:** quét QR sinh ra bằng ứng dụng của ít nhất ba ngân hàng khác nhau. Đúng số tài khoản, tên người nhận, số tiền và nội dung. Chuyển thật 2.000đ.
  - 17/12/2026: ZaloPay và Techcombank chuyển thật 2.000đ vào VA BIDV. API SePay trả về cả hai, đúng số tiền, và `_find_reference` tìm ra mã trong cả hai nội dung, dù mỗi bên chèn thêm mã riêng ở trước hoặc sau (`ZP... EVHTESTQR2`, `EVHTESTQR2 FT...`).
  - 19/12/2026: Nam Á Bank chuyển thật 10.000đ, vì ứng dụng này không cho chuyển dưới 2.000đ. API SePay trả về đúng số tiền, nội dung giữ nguyên là `EVHTESTQR3`.

**Đạt khi** cả ba ứng dụng điền đúng cả bốn thông tin.

### 3.14 Các luật nghiệp vụ nhỏ

🟡 · 1,5 ngày

Mỗi dòng là một commit kèm một test.

| # | Luật mới | Cách làm |
| --- | --- | --- |
| #23 | Không hạ quyền admin cuối cùng | **Đã làm.** Admin không gỡ được quyền admin của chính mình (409). Khi gỡ quyền người khác, `set_role` khoá mọi dòng admin theo thứ tự `id`. Trong hai admin gỡ quyền nhau cùng lúc, người đến sau thấy mình không còn là admin và nhận 403. Người gỡ quyền luôn là một admin khác, nên luôn còn ít nhất một admin. Vì vậy không cần đếm và không cần mã `LAST_ADMIN` |
| #24 | Đổi role không làm mất vé | **Đã làm.** `GET /orders/{id}`, `/me/orders`, `/me/tickets` dùng `get_current_user` thay cho `require_role("customer")`. Dữ liệu đã lọc theo chủ sở hữu |
| #28 | Tìm thành phố không phân biệt hoa thường | **Đã làm.** So `lower(venues.city)`, đổi index `ix_venues_city` sang `lower(city)`. Thêm `GET /cities` để frontend dùng danh sách chọn |
| #36 | Sửa lỗi chính tả sau khi publish | **Đã làm.** `PATCH /admin/events/{id}` cho `title` và `description`, có ghi nhật ký |
| #50 | Đổi giá khi đang bán | **Đã làm.** Organizer bị chặn đổi giá ngay từ lúc gửi duyệt, nếu không admin có thể duyệt một mức giá chưa ai xem. Admin đổi được bằng `PATCH /admin/ticket-categories/{id}` |
| #58 | Venue quá lớn | **Đã làm.** Tổng số ghế tối đa 100.000, kiểm tra trong `VenueIn` |
| #59 | Sửa venue nhập sai | **Đã làm.** `DELETE /admin/venues/{id}` khi chưa show nào dùng. Sửa bằng cách xoá rồi tạo lại. Venue bị khoá dòng trong lúc xoá, nên một show đang được thêm vào nó hoặc được thấy và nhận 409, hoặc phải chờ rồi hỏng vì khoá ngoại |
| #62 | Duyệt sự kiện toàn show đã qua | **Đã làm.** `approve` trả 409 nếu không còn show nào ở tương lai |
| | Khách sửa được họ tên của mình (quyền chỉnh sửa dữ liệu, [7.2](#72-pháp-lý-và-kế-toán)) | **Đã làm.** `PATCH /me` `{full_name}` |
| #135 | Chấp nhận đơn chuyển thiếu | **Đã làm.** `POST /admin/orders/{id}/accept` `{note}` cho đơn `NEEDS_REVIEW`: thử bán lại đúng ghế cũ như luồng chuyển muộn. Ghế đã mất thì 409 |

**Kiểm tra.** Test của từng dòng phải chứng minh:
- [x] #23: hai admin hạ quyền nhau cùng lúc thì đúng một người thành công.
- [x] #24: khách có vé được nâng thành organizer vẫn mở được `/me/tickets`.
- [x] #28: `city=hanoi` tìm ra show ở `Hanoi`.
- [x] #36, #50: organizer bị từ chối; admin làm được và có dòng trong `admin_actions`.
- [x] #58: venue 100.001 ghế nhận 422.
- [x] #59: xoá venue đang có show nhận 409.
- [x] #62: sự kiện chỉ có show đã qua nhận 409.
- [x] #135: ghế còn trống thì đơn thành `PAID` và có vé; ghế đã bán thì 409, trạng thái đơn không đổi.

**Đạt khi** cả mười dòng có test, và `scenarios.md` đã cập nhật.

### 3.15 Khoá ghế không bán và vé mời

🟡 · 2 ngày

**Vì sao.** Chưa có trong tài liệu cũ, nhưng sự kiện thật nào cũng cần: ghế bị cột che, ghế cho máy quay, ghế của nhà tài trợ. Hiện mọi ghế của venue đều bị đem bán.

**Cách làm.**
1. Thêm trạng thái ghế `BLOCKED`. Ràng buộc `hold_matches_status` đổi thành `(status IN ('AVAILABLE', 'BLOCKED')) = (hold_id IS NULL)`.
2. `POST /shows/{id}/seats/block` và `/unblock` `{seat_ids}` cho organizer. Dùng UPDATE có điều kiện từ `AVAILABLE`, nên không bao giờ đụng ghế đang có người giữ.
3. Vé mời: `POST /shows/{id}/invitations` `{seat_id, email, full_name}` phát vé thẳng từ ghế `BLOCKED`, giá 0. Phải nới ràng buộc `tickets.price > 0` thành `>= 0`, và `order_id` của vé được phép trống.
4. Doanh thu và báo cáo tách riêng số vé mời.

**Kiểm tra.** Test: ghế khoá không giữ được; khoá ghế đang có người giữ thì 409; vé mời soát được ở cổng; doanh thu không đổi.

**Đạt khi** test đạt, và `data-model.md`, `flows.md` mục 1 đã cập nhật.

**Kết quả (18/12/2026).** Xong, khác kế hoạch một chỗ: ghế đã phát vé mời chuyển sang trạng thái thứ năm, `INVITED`, thay vì ở lại `BLOCKED`. Nếu vẫn là `BLOCKED`, lệnh mở khoá phải kiểm tra "chưa có vé" bằng một truy vấn phụ, mà truy vấn phụ không thấy vé vừa phát ở giao dịch chạy song song, nên ghế có thể bị bán lần hai. Với `INVITED`, mọi điều kiện nằm ngay trên dòng ghế. Ràng buộc `price` của `tickets`: có đơn thì giá > 0 và không có khách mời, không có đơn thì giá 0 và có `guest_email`. 

**Quản lý vé mời (19/12/2026).** Organizer xem danh sách khách mời, gửi lại email (3 lần mỗi giờ) và thu hồi vé mời; test ở `tests/test_invitations.py`. Chi tiết:
- Thu hồi là **xoá** vé, không đánh dấu đã huỷ. Nhờ vậy doanh thu, số người vào cổng và `check.sql` không phải loại trừ thêm một loại vé, và ghế mời được người khác ngay. Đổi lại, cổng báo "không tìm thấy vé" chứ không phải "vé đã thu hồi".
- Ghế về `BLOCKED`, không tự mở bán. Khách đã vào cổng thì không thu hồi được.
- Email còn đang chờ của một vé đã thu hồi thì bỏ qua, không thử lại. Vé mời còn đang chờ gửi khi show bị huỷ cũng không gửi nữa.

### Cổng 3

- [ ] Mọi bước 🔴 của giai đoạn 3 đã tick.
- [ ] Một người chưa từng thấy dự án tự đăng ký, xác minh email, mua vé ở dev, không cần bạn giúp.
- [x] `docs/api.md` khớp với `/docs`. Ngày 24/12/2026, so bằng script: đủ 82 endpoint và 29 mã lỗi.

---

## Giai đoạn 4: Hạ tầng và deploy

Làm toàn bộ giai đoạn này trên **staging** trước. Khi staging chạy ổn một tuần thì lặp lại y hệt cho production.

### 4.1 Máy chủ

🔴 · 1 ngày cho mỗi máy

**Cần có.** VPS Ubuntu LTS, 4 vCPU / 8 GB RAM / 80 GB SSD cho production, 2 vCPU / 4 GB cho staging. Vùng Singapore hoặc trong nước.

**Cách làm.** Đăng nhập bằng `root` lần đầu:

1. Cập nhật và bật vá lỗi tự động:

```bash
apt update && apt -y full-upgrade && apt -y install unattended-upgrades ufw git
dpkg-reconfigure -plow unattended-upgrades
timedatectl set-timezone UTC && timedatectl status     # phải có: System clock synchronized: yes
```

   Đồng hồ lệch quá 5 phút thì mọi webhook của SePay bị từ chối (#100).

2. Cài Docker theo hướng dẫn chính thức cho Ubuntu (kho `download.docker.com`, không dùng gói `docker.io` của Ubuntu). Rồi tạo `/etc/docker/daemon.json`:

```json
{
  "log-driver": "local",
  "log-opts": { "max-size": "20m", "max-file": "5" },
  "live-restore": true
}
```

   Thiếu `log-opts` thì log sẽ đầy ổ đĩa vào đúng ngày bán đông.

3. Hai người dùng, hai vai trò:

```bash
adduser --disabled-password --gecos "" ops && usermod -aG sudo,docker ops      # bạn
adduser --disabled-password --gecos "" deploy && usermod -aG docker deploy     # GitHub Actions, và chủ của /srv/eventhub
```

   Thành viên nhóm `docker` có quyền tương đương `root`. Vì vậy khoá SSH của `deploy` bị giới hạn chỉ chạy được một lệnh, ở bước 4.6.

4. Khoá SSH: chép khoá công khai của bạn vào `ops`, **thử đăng nhập từ cửa sổ khác trước**, rồi tạo `/etc/ssh/sshd_config.d/10-eventhub.conf`:

```text
PasswordAuthentication no
PermitRootLogin no
AllowUsers ops deploy
```

5. Tường lửa: chỉ mở SSH. Web đi qua Tunnel nên không cần mở 80 hay 443.

```bash
ufw default deny incoming && ufw limit 22/tcp && ufw enable
```

6. Hệ thống: `echo 'vm.overcommit_memory = 1' > /etc/sysctl.d/99-redis.conf && sysctl --system`. Redis cần dòng này để ghi được dữ liệu xuống đĩa khi thiếu RAM.
7. Lấy code: `git clone https://github.com/<bạn>/EventHub.git /srv/eventhub && chown -R deploy:deploy /srv/eventhub`. Từ đây, mọi lệnh trong `/srv/eventhub` chạy bằng `deploy`: `sudo -iu deploy`.

**Kiểm tra.**
- [ ] Từ máy bạn: `nmap -Pn -p- <IP máy chủ>` chỉ thấy cổng 22.
- [ ] `ssh -o PubkeyAuthentication=no ops@<IP>` bị từ chối.
- [ ] Khởi động lại máy, đăng nhập lại được.

**Đạt khi** ba điều trên đúng.

**Staging (21/12/2026).** Staging chạy trên một máy Ubuntu 24.04 ở nhà đang có Coolify, không phải VPS. Đã làm bước 6 (`vm.overcommit_memory = 1`) và bước 7 (user `deploy`, `/srv/eventhub`); máy đã tắt đăng nhập SSH bằng mật khẩu. Khởi động lại máy thì cả cụm và Coolify tự chạy lại. Chưa làm tường lửa và hai mục kiểm tra đầu.
- EventHub chạy cạnh Coolify, không chạy qua Coolify. Coolify deploy lại cả file compose một lượt, đúng kiểu đã gây lỗi 502 ở [4.6](#46-deploy-tự-động-và-quay-lui), còn production không có Coolify. Hai bên không đụng nhau: `compose.prod.yml` không mở cổng nào, Traefik của Coolify bỏ qua container không mang nhãn của nó, và dải `172.30.0.0/24` còn trống.
- Trong Coolify, mục Docker Cleanup phải tắt "Delete Unused Volumes". Nếu không, volume Postgres có thể bị xoá vào lúc cụm EventHub đang dừng.
- Coolify mở các cổng 80, 443, 8000, 8080 trên mọi giao diện mạng, và Docker đi vòng qua `ufw`. Chỉ an toàn khi router không chuyển cổng nào vào máy.
- Máy này mạnh hơn VPS production dự kiến, nên số đo ở [6.2](#62-đo-mốc-1000-khách-trên-staging) trên máy này sẽ đẹp hơn thực tế. Khi đo, giới hạn CPU và RAM của container, hoặc đo lại trên VPS.
- Terminal Ghostty: Ubuntu không biết loại terminal `xterm-ghostty`, nên `nano` báo "Error opening terminal". Chạy `export TERM=xterm-256color` trước.

### 4.2 Compose cho production

🔴 · 0,5 ngày · sau 2.1, 4.1

**Cách làm.** Dùng [`compose.prod.yml`](../compose.prod.yml) và [`ops/postgres/`](../ops/postgres). Vì sao file này khác `docker-compose.yml`:

| Thiết lập | Lý do |
| --- | --- |
| `name: eventhub-prod` | **Không được** đặt là `eventhub`. Đó là tên cụm dev, và chạy nhầm trên máy dev sẽ thay mất container Postgres đang có |
| Không có mục `ports` | Không gì trong cụm nghe ra ngoài. Docker mở cổng bằng `iptables`, đi vòng qua `ufw`, nên chỉ một dòng `ports: 5432:5432` là đủ để cả thế giới thấy DB |
| `init: true` | Worker dừng trong 0,1 giây thay vì 10 giây rồi bị giết |
| `mem_limit` bằng `memswap_limit` | Một container dùng quá nhiều bộ nhớ thì chỉ mình nó chết, không kéo theo Postgres |
| `read_only`, `cap_drop: ALL`, `no-new-privileges` | Kẻ xâm nhập app không ghi được gì lên đĩa, không leo thang quyền |
| Redis `noeviction` | Các khoá của hàng chờ có thời hạn sống. Mọi chính sách `volatile-*` có thể xoá chúng, tức là đuổi khách khỏi hàng |
| Redis `appendonly` và volume | Redis khởi động lại thì hàng chờ còn nguyên |
| Postgres `archive_timeout=60` | Mất tối đa khoảng 1 phút dữ liệu ([4.8](#48-sao-lưu-và-khôi-phục)) |

Tạo bốn file trong `/srv/eventhub`, quyền `600`: `.env`, `.env.app`, `.env.postgres`, `.env.alloy`. Nội dung ở [Phụ lục B](#phụ-lục-b-biến-môi-trường).

**App không được dùng user chủ bảng.** Image Postgres tạo `POSTGRES_USER` là **superuser**. Đã thử: user đó chạy được lệnh shell trên máy chủ DB và đọc được file bất kỳ. `ops/postgres/app-role.sql` tạo user thứ hai, `eventhub_app`, chỉ đọc ghi dữ liệu. Bản thử cho thấy user này đi được trọn luồng mua vé, còn `ALTER TABLE`, `COPY ... TO PROGRAM` và `pg_read_file` đều bị từ chối. Nhật ký `admin_actions` thì user này chỉ thêm và đọc được, không sửa, không xoá. `DATABASE_URL` trong `.env.app` dùng `eventhub_app`; chỉ migration dùng user chủ bảng.

Khởi động lần đầu, khi chưa có deploy tự động:

```bash
cd /srv/eventhub
export COMPOSE_FILE=compose.prod.yml TAG=<mã commit đã build ở CI>
docker compose build postgres
docker compose up -d --wait postgres redis
docker compose exec -T postgres psql -U eventhub -v password='<mật khẩu của eventhub_app>' < ops/postgres/app-role.sql
docker compose run --rm migrate
docker compose up -d --wait api_a api_b api_c api_d worker web
docker compose up -d nginx
docker compose run --rm api_a python -m app.seed admin <email của bạn>
echo "$TAG" > .release
```

**Làm bước 3 của [4.8](#48-sao-lưu-và-khôi-phục) ngay trong ngày.** Chưa có kho sao lưu thì Postgres giữ lại mọi file WAL để chờ gửi, tới 16 MB mỗi phút khi có ghi, tức khoảng 23 GB mỗi ngày, cho tới khi đầy đĩa.

**Kiểm tra.**
- [x] `docker compose ps`: mọi dịch vụ `healthy` hoặc `running`.
- [x] `docker compose exec nginx curl -s -H 'Host: api.<domain>' http://127.0.0.1/health/ready` trả `"status":"ok"`.
- [x] `time docker compose stop worker` dưới 2 giây.
- [x] `docker compose restart redis`, rồi poll hàng chờ: vị trí không mất.
- [x] `docker compose exec api_a touch /srv/x` báo lỗi "Read-only file system".
- [x] `docker compose exec api_a printenv | grep -c TUNNEL` trả `0`.
- [x] `docker compose exec postgres psql -U eventhub -Atc "SELECT usename, usesuper FROM pg_user"`: `eventhub_app` là `f`.

**Đạt khi** bảy điều trên đúng, và cụm tự chạy lại sau khi khởi động lại máy.

**Kết quả (19/12/2026).** Đã chạy sáu dịch vụ (chưa có cloudflared và Alloy, vì cần tài khoản) trên máy dev, dựng từ số không bằng đúng các lệnh trên, với mật khẩu giả. Cả bảy mục kiểm tra đều đạt; để trống ô vuông vì phải làm lại trên VPS.
- 100 khách mua trọn luồng bằng k6, qua nginx và user `eventhub_app`: 100 đơn `PAID`, 200 vé, `check.sql` toàn 0, không lỗi nào. nginx chia 566 và 568 request cho hai bản API.
- Worker dừng trong 0,2 giây. Redis khởi động lại: khách vẫn giữ số 491, vị trí giảm từ 479 xuống 471 vì hàng chờ vẫn chạy tiếp. Giết tiến trình trong `worker` và `api_a`: Docker tự chạy lại.
- Sửa so với bản mẫu: healthcheck của Postgres hỏi qua TCP (`-h 127.0.0.1`), vì lúc tạo dữ liệu lần đầu, một Postgres tạm trả "sẵn sàng" qua socket rồi tắt đi. Image Alloy ghim `v1.22.1`, bản đã `validate`.
- CI kiểm tra cú pháp `compose.prod.yml`. Dependabot theo dõi cả các image trong hai file compose và `ops/postgres`, trừ phiên bản lớn của Postgres: bản mới không đọc được dữ liệu của bản cũ.

**Kết quả trên staging (21/12/2026).** Dựng bằng đúng các lệnh trên, cả 7 dịch vụ. Năm mục đã đánh dấu là đạt; hai mục còn lại đạt ngày 24/12/2026: worker dừng trong 0,2 giây (ba lần), Redis khởi động lại mất 0,7 giây và khách vẫn giữ số 600, chỉ một lượt poll nhận 503. Khởi động lại máy: cả cụm tự chạy lại trong khoảng một phút, `pgbackrest check` vẫn đạt.
- Chạy `docker compose run --rm --no-deps api_a python -c "import app.config"` trước khi dựng: lệnh này báo ngay biến nào còn thiếu trong `.env.app`, chưa cần tới DB.
- `.env` có `TAG=unused`, nên mọi lệnh `docker compose` gõ tay phải chạy sau `export TAG=$(cat .release)`. Thiếu dòng đó thì `docker compose up -d nginx` cố dựng lại API bằng image `:unused` và báo lỗi.
- Thêm `COMPOSE_FILE=compose.prod.yml` vào `.env` để khỏi phải `export COMPOSE_FILE` mỗi lần.

### 4.3 nginx

🔴 🧪 · 0,5 ngày

**Vì sao.** nginx chia tải giữa các bản API, nén JSON, chặn request quá lớn (#43), và giấu các đường dẫn nội bộ.

**Cách làm.** Dùng [`ops/nginx/nginx.conf`](../ops/nginx/nginx.conf), không phải sửa gì. Điểm cần hiểu:

- **Tên miền.** Tên bắt đầu bằng `admin.` hoặc `admin-` là của admin; mọi tên khác nhận trang web cùng API công khai. Vì vậy staging và production dùng chung một file. Đừng sửa file này trên máy chủ: `deploy.sh` lấy nó từ git, và `git checkout` sẽ báo lỗi. Chỉ những tên khai trong Tunnel mới tới được nginx.
- **Trang web.** Hai container `web_a` và `web_b` ([`web/Dockerfile`](../web/Dockerfile)) giữ các file đã build, và gắn các header bảo mật vào đó, gồm Content-Security-Policy chặt: trình duyệt chỉ chạy script của chính trang này và của Turnstile. nginx đứng trước, nên trang web và API có cùng một tên miền: không cần CORS, và cookie của Access áp dụng cho cả hai. Có hai container để deploy thay từng cái một. Đo ngày 24/12/2026 trên máy dev: chỉ có một container thì mỗi lần thay, trang web tắt tới 6,4 giây (785 trên 2.388 request nhận 503); có hai thì 0 lỗi trên 9.921 request sau ba lần thay. Trong vài giây một container đã mới còn một container chưa, file trong `/assets/` không thấy ở bản này thì nginx hỏi bản kia; thiếu bước đó thì khách mở trang đúng lúc ấy thấy trang trắng.
- **Xem trước link chia sẻ.** Facebook và Zalo không chạy JavaScript. nginx chèn vào mỗi trang các thẻ `og:` mà API viết (`/_head/events/{id}`), và giữ lại 60 giây. API không trả lời trong 2 giây, hoặc một địa chỉ mở quá 50 trang mỗi giây (sau 200 lượt dồn, tính riêng với API), thì trang vẫn mở, chỉ mang tên EventHub ([`ops/nginx/website.conf`](../ops/nginx/website.conf)).
- **Máy tìm kiếm.** Cùng chỗ đó, API viết thêm ngày, nơi và giá thấp nhất của từng suất diễn theo schema.org, để Google hiện chúng ngay trong kết quả. `/sitemap.xml` liệt kê mọi sự kiện còn suất diễn sắp tới, vì trang chủ chỉ hiện 24 suất đầu; `/robots.txt` chỉ tới file đó.
- **Dữ liệu tới cùng lúc với code.** nginx chèn thêm một thẻ `preload` cho lời gọi API đầu tiên của trang chủ và trang sự kiện, nên trình duyệt gửi nó ngay, không chờ tải xong code. Đo ngày 25/12/2026 trên máy dev, giả lập 4G chậm và CPU chậm 4 lần: chữ ở trang chủ hiện sau 2,4 giây thay vì 3,7. Địa chỉ trong thẻ phải trùng với lời gọi trong code, nếu không thì trang tải hai lần (`web/e2e/outside.spec.ts` kiểm tra).
- **IP của khách.** Chỉ tin header `CF-Connecting-IP` khi request tới từ mạng nội bộ của cụm. Sau đó ghi đè `X-Forwarded-For` bằng đúng một địa chỉ. uvicorn tin header này vì có `FORWARDED_ALLOW_IPS=172.30.0.0/24`. Sai chỗ này thì hoặc mọi khách bị tính chung một IP, hoặc kẻ gian tự chọn IP để lách giới hạn.
- **`resolve` trong `upstream`.** Container mới có IP mới. Thiếu `resolve` thì nginx cứ gửi vào IP cũ. Cần nginx từ 1.27.3.
- **`resolver_timeout 2s`.** DNS của Docker trả SERVFAIL cho tên của container đang tắt. Khi đó nginx giữ IP cũ, và chỉ hỏi lại sau `resolver_timeout`, mặc định 30 giây; `valid=5s` không áp dụng cho lần hỏi hỏng. Đo ngày 24/12/2026 trên máy dev, 50 request mỗi giây, mỗi cách ba lượt:

  | | Mặc định | `2s` |
  | --- | --- | --- |
  | Thay lần lượt 4 bản API, mỗi bản vắng 1 giây | 2 lỗi trên 7.500 request; 2 trên 12 lần, bản mới bị bỏ quên hơn 20 giây | 0 lỗi; chậm nhất 4,5 giây |
  | Một bản chết, 6 giây sau chạy lại ở IP khác | được dùng lại sau 27 giây; 46 request chờ hơn 1 giây | được dùng lại sau 1,4–1,8 giây; 2 request chờ hơn 1 giây |

  Mỗi lần một bản chết đột ngột vẫn mất 1 request: nó đang chờ ở IP cũ đúng lúc nginx đổi sang IP mới.
- **Mỗi bản API được khai hai lần trong `upstream`.** Lần đầu với `max_fails=1`: bản nào không nhận kết nối trong 2 giây thì được bỏ qua 2 giây. Lần sau với `backup max_fails=0`: khi **mọi** bản đều đang bị bỏ qua thì đó là quá tải chứ không phải chết máy, nên nginx vẫn gửi tiếp. Thiếu phần `backup`, nginx từ chối tất cả ngay lập tức dù API vẫn chạy ([6.2](#62-đo-mốc-1000-khách-trên-staging)). Chỉ dùng `max_fails=0` cho danh sách chính thì cũng không được: đã thử, giết một bản API ở 500 lượt mỗi giây thì 130 request nhận 503.
- **Giới hạn body.** 64 KB cho mọi đường dẫn, 6 MB riêng cho poster, 1 MB ở tên miền admin vì venue 40.000 ghế nặng khoảng 90 KB.
- **Giới hạn theo địa chỉ.** Danh sách show, `/cities`, trang sự kiện và sơ đồ ghế: mỗi IP được 200 lượt dồn, rồi 50 lượt mỗi giây; IPv6 thì cả dải /64 tính là một, như trong app. Quá thì 429 `RATE_LIMITED` kèm `Retry-After`. Con số để cao vì cả một trường học hay nhà mạng có thể dùng chung một IP. `seats/status` không bị tính, vì trang chọn ghế hỏi nó liên tục. Đặt ở nginx vì gói Cloudflare Free chỉ có một luật tần suất, đã dành cho `/auth/` ([4.4](#44-cloudflare-tunnel-access-waf)).
- **Lỗi do nginx tự trả** (413, 429, 503) có thân JSON đúng khuôn của API, kèm `Access-Control-Allow-Origin`. Thiếu header này thì trình duyệt giấu nội dung lỗi với frontend.
- **Log** không ghi token hàng chờ nằm trong URL.
- **`/api/v1/admin/`, `/metrics`, `/docs`** trả 404 ở tên miền công khai.

**Kiểm tra.** Đã đúng ở bản thử. Làm lại trên staging, từ trong máy chủ:

```bash
n() { docker compose exec -T nginx curl -s -o /dev/null -w '%{http_code}\n' -H "Host: $1" "http://127.0.0.1$2"; }
n api.<domain> /api/v1/admin/events      # 404
n admin.<domain> /api/v1/admin/events    # 401
n <domain> /                             # 200, trang web
n api.<domain> /metrics                  # 404
```

Trên staging (21/12/2026), ba lệnh `n` về API, với `api-staging` và `admin-staging`, cho đúng 404, 401, 404; `/docs` cũng trả 404. Ba mục dưới đây đạt ở staging ngày 24/12/2026.

- [x] Đăng nhập sai từ điện thoại dùng 4G, rồi `docker compose exec redis redis-cli --scan --pattern 'rl:login:ip*'`: thấy đúng IP công cộng của điện thoại, không phải `172.30.*`. Trình duyệt điện thoại không gửi được `POST` khi chưa có trang web, nên đã thử làm hai nửa: request của điện thoại tới nginx mang đúng địa chỉ IPv6 công cộng của nó, và một lần đăng nhập sai gửi qua nginx với địa chỉ đó được tính cho dải /64 của điện thoại.
- [x] Gửi body 200 KB tới `/auth/register`: nhận 413 với thân JSON đúng khuôn lỗi của API.
- [x] Sơ đồ ghế có `Content-Encoding: gzip` khi gửi `Accept-Encoding: gzip`. Bản thử: 138 KB còn 18 KB với 1.000 ghế. Staging (24/12/2026): 3,43 MB còn 447 KB với 25.000 ghế.

**Đạt khi** mọi điều trên đúng.

**Kết quả (19/12/2026).** Mọi mục trên đạt trên máy dev, trừ phần điện thoại (thử sau, ở staging): ở đây IP khách được giả bằng `CF-Connecting-IP`, và `X-Forwarded-For` do khách tự gửi bị bỏ qua.
- Bản mẫu có ba lỗi đã sửa: không nhận `api-staging.<domain>`; lỗi 413 và 503 thiếu header CORS; venue lớn bị chặn ở 64 KB. Ngoài ra log có token hàng chờ.
- Đường dẫn admin vẫn bị giấu khi viết kiểu khác: `//admin`, `%61dmin`, `x/../admin`.
- 200 request mỗi giây trong lúc thay lần lượt hai bản API, 3 vòng: 0 lỗi trên 17.001, chậm nhất 61 ms. Tắt hẳn một bản 8 giây, 3 lần: 0 lỗi trên 15.001, một request chờ 2 giây.
- Giới hạn đã biết: khi một bản API tắt hẳn, request đang nối tới bản đó có thể nhận 503, nếu đúng lúc đó nginx cập nhật danh sách máy chủ từ DNS. Đo ngày 23/12/2026, giết hai bản lần lượt ở 500 lượt mỗi giây: 1 lỗi trên 15.001.
- CI khởi động nginx với file này và kiểm tra các đường dẫn nội bộ trả 404. Đã thử ngược: bỏ luật `/metrics`, bỏ luật admin, sai cú pháp; lần nào CI cũng đỏ.
- Giới hạn theo địa chỉ (23/12/2026), thử trong container thật: một IP gọi danh sách show 1.000 lần liền thì 205 lượt qua và 795 lượt nhận 429; IP khác, dải /64 khác và `seats/status` không bị ảnh hưởng. CI kiểm tra lại, và đã thử ngược: bỏ `limit_req`, hoặc tính cả `seats/status`, thì CI đỏ.
- Vì sao cần: 60 khách mua vé trong lúc 100 kết nối gọi `GET /shows` với `from` luôn đổi, 20 show 20.000 ghế, bốn API trên máy dev. p95 của giữ ghế, tạo đơn và webhook là 3.417, 2.879 và 2.204 ms; đếm ghế riêng theo show thì còn 620, 484 và 391 ms; chỉ còn 50 lượt gọi mỗi giây như nginx cho qua thì 26, 18 và 22 ms, bằng lúc không ai gọi dồn.

### 4.4 Cloudflare: Tunnel, Access, WAF

🔴 · 1 ngày

**Cách làm.**

1. **Tunnel.** Cloudflare → Networking → Tunnels → tạo một tunnel cho mỗi môi trường. Chép token vào `TUNNEL_TOKEN` trong `.env`. Thêm ba địa chỉ, đều trỏ về `http://nginx:80`: `<domain>` (trang web, đúng giá trị `FRONTEND_URL`), `api.<domain>` và `admin.<domain>`. Rồi `docker compose up -d --no-deps cloudflared`; thiếu `--no-deps` thì Compose kéo theo cả API và tìm image `unused` ghi trong `.env`. Tên của admin phải bắt đầu bằng `admin.` hoặc `admin-`: nginx chỉ mở API cho admin ở đó, nên đặt tên khác thì trang admin không dùng được. Tên miền của trang web cũng phải nằm trong danh sách của widget Turnstile, nếu không thì không ai đăng ký được (lỗi 110200).

2. **Access cho admin.** Zero Trust → Access → tạo ứng dụng cho `admin.<domain>`, chỉ cho phép email của bạn, đăng nhập bằng mã gửi qua email. Gói miễn phí cho tối đa 50 người. Nhờ vậy, lộ mật khẩu admin thôi là chưa đủ để vào: đây là lớp xác thực thứ hai mà không phải viết code.
   - Trang admin **phải nằm cùng tên miền** `admin.<domain>`. Access nhận ra bạn bằng cookie; gọi từ tên miền khác thì trình duyệt không gửi cookie đó, và CORS `*` cũng không cho phép. Vì vậy nginx hiện cùng trang web đó ở cả `admin.<domain>`: mở `https://admin.<domain>/admin`.
   - Gọi từ terminal: `cloudflared access curl https://admin.<domain>/api/v1/admin/orders -H "Authorization: Bearer ..."`.
   - Ở staging, làm tương tự cho `staging.<domain>`. Tạo ứng dụng Access **trước** khi thêm địa chỉ vào Tunnel, để trang không lúc nào mở cho người lạ.
   - Làm tương tự cho `api-staging.<domain>`, trừ hai đường dẫn webhook của SePay và Resend cùng `/health/live`: thêm chính sách Bypass cho ba đường dẫn này.

3. **SSL/TLS → Edge Certificates:** bật "Always Use HTTPS", TLS tối thiểu 1.2, và HSTS với thời hạn ngắn (1 tháng) trước, tăng dần sau. Để tắt includeSubDomains và Preload. Các mục này áp dụng cho cả tên miền, gồm mọi trang khác dùng chung nó.

4. **Tắt Bot Fight Mode** (Security → Settings, lọc "Bot traffic"). Nó có thể chặn API, ứng dụng di động và webhook. Gói Free không miễn trừ được từng đường dẫn, vì luật WAF không có tác dụng với nó. Việc chống bot do Turnstile lo ([3.4](#34-captcha-khi-đăng-ký)).

5. **Luật WAF** (gói Free có 5 luật, không dùng được biểu thức chính quy):

| Luật | Biểu thức | Hành động |
| --- | --- | --- |
| Đường dẫn rác | `http.host eq "api.<domain>" and not starts_with(http.request.uri.path, "/api/") and not starts_with(http.request.uri.path, "/health/") and not starts_with(http.request.uri.path, "/cdn-cgi/")` | Block |
| Phương thức lạ | `http.host in {"<domain>" "api.<domain>" "admin.<domain>"} and not http.request.method in {"GET" "POST" "PUT" "PATCH" "DELETE" "OPTIONS" "HEAD"}` | Block |

   Luật thứ nhất chỉ dành cho `api.<domain>`: đừng thêm tên của trang web vào, vì trang web dùng mọi đường dẫn. `/cdn-cgi/` là đường dẫn Cloudflare tự dùng, kể cả cho trang đăng nhập Access. Cả hai luật ghi rõ tên máy, vì trang khác có thể dùng chung tên miền.

   Chỉ dùng **Block** cho API, đừng dùng Managed Challenge. Ứng dụng gọi API không hiện được trang thử thách nên sẽ hỏng.

6. **Giới hạn tần suất** (gói Free có 1 luật, đếm theo IP trong 10 giây): đường dẫn bắt đầu bằng `/api/v1/auth/`, quá 50 request mỗi 10 giây thì chặn 10 giây. Để cao như vậy vì cả một trường học hay một nhà mạng có thể dùng chung một IP. Gói Free chỉ lọc được theo đường dẫn, nên luật này áp dụng cho mọi trang dưới tên miền.

**Kiểm tra.**
- [x] `curl -s https://api.<domain>/health/live` trả đúng mã commit.
- [x] `curl -s -o /dev/null -w '%{http_code}' https://admin.<domain>/api/v1/admin/events` trả 302 hoặc 403 của Access, **không phải** 401 của app.
- [x] `curl -sI http://api.<domain>/health/live` chuyển hướng sang `https`. Ở staging ngày 24/12/2026: 301.
- [x] `https://api.<domain>/wp-login.php` trả 403. Ở staging ngày 24/12/2026: 403, cả với `/.env`, `/` và phương thức `PROPFIND`.
- [x] Quá 50 request tới `/api/v1/auth/` trong 10 giây thì nhận 429, khoảng 10 giây sau tự mở lại. Ở staging ngày 24/12/2026: 30 request liền nhau qua hết, 75 trong 100 request tiếp theo bị chặn. Trong lúc đó webhook và `/health/live` gọi từ chính IP đó vẫn chạy.
- [x] Trong SePay (chế độ Test), gửi thử một giao dịch: SePay ghi thành công, và log của nginx có request đó với mã 200, tức là Cloudflare không chặn. Ở staging ngày 24/12/2026, khi mọi luật đã bật: 200 sau 0,03 giây; giao dịch không có mã đơn được giữ lại là `UNMATCHED`.

**Đạt khi** mọi điều trên đúng.

**Kết quả trên staging (21/12/2026).** Đã làm bước 1 (Tunnel) và bước 2 (Access).
- Giao diện Cloudflare mới chỉ cho thêm route sau khi connector đã nối. Vì vậy chạy `docker compose up -d --no-deps cloudflared` sớm, ngay khi `.env` có `TUNNEL_TOKEN`; ba file `.env` còn lại chỉ cần tồn tại. Route là loại "Published application", Service `http://nginx:80`.
- Tài khoản Zero Trust mới chưa có cách đăng nhập nào ngoài "Cloudflare": phải thêm One-time PIN ở Integrations → Identity providers. Ba đường dẫn Bypass (hai webhook và `/health/live`) nằm trong một app Access riêng; Access xét đường dẫn cụ thể nhất trước.
- Gọi từ ngoài vào: ba đường dẫn Bypass tới được app; `/health/ready` và mọi đường dẫn ở `admin-staging` bị chuyển sang trang đăng nhập. Qua được Access thì app trả 401 vì chưa có token.
- Webhook SePay (Test) lúc đầu nhận 200 nhưng app bỏ qua giao dịch ("went to another account"): `BANK_ACCOUNT_NUMBER` phải là số VA, như #95. Từ 23/12/2026, giao dịch như vậy mà có mã đơn thì được giữ lại và báo lỗi (#108). Từ 20:39 tới khoảng 21:45 giờ Việt Nam, SePay báo "Connection timed out", dù từ nơi khác endpoint trả lời trong 0,1 giây; có một lần app đã trả 200 mà SePay vẫn ghi lỗi. Lỗi tự hết. `sweep_transfers` đã ghi bù đủ các giao dịch, và mục Security → Events chưa được xem.

**Kết quả trên staging (24/12/2026).** Bước 3 tới 6 xong.
- "Always Use HTTPS" và TLS 1.2 đã bật từ trước: TLS 1.0 và 1.1 bị từ chối. HSTS là `max-age=2592000`.
- Lần lưu HSTS đầu tiên, Cloudflare ghi là vừa đổi mà header không xuất hiện. Nhiều khả năng công tắc "Enable HSTS" bên trong hộp thoại còn tắt. Vì vậy kiểm tra bằng header, đừng nhìn nút: `curl -s -o /dev/null -D - https://api.<domain>/health/live | grep -i strict-transport`.
- Ba đường dẫn Bypass, trang đăng nhập Access và một trang khác cùng tên miền chạy như trước khi có luật.
- `cloudflared access login` phải kèm một đường dẫn mà luật "Đường dẫn rác" cho qua, ví dụ `https://api-staging.<domain>/api/v1/shows`. Chỉ ghi tên miền thì lần đăng nhập kết thúc ở `/` và bị luật đó chặn ("Sorry, you have been blocked").
- Khi dựng production: tạo tunnel và Access riêng, rồi thêm tên miền của nó vào hai luật chặn và luật cache ở [4.5](#45-cache-dữ-liệu-công-khai-ở-cdn). HSTS, Bot Fight Mode và giới hạn tần suất đã áp dụng cho cả tên miền.

### 4.5 Cache dữ liệu công khai ở CDN

🔴 · 0,5 ngày · phần header đã 🧪

**Vì sao.** Danh sách show, trang sự kiện và sơ đồ ghế giống nhau với mọi người, nhưng hiện mọi lượt xem đều đi tới máy chủ (S5). Sơ đồ 20.000 ghế nặng 2,68 MB; 1.000 người cùng mở là 2,7 GB.

Cloudflare có bốn quy tắc dễ làm hỏng việc này:
- JSON **không** được cache mặc định. Phải có Cache Rule.
- 404 không có `Cache-Control` bị giữ 3 phút. Sự kiện vừa được duyệt vẫn báo không tìm thấy.
- Có `s-maxage` thì `stale-while-revalidate` bị bỏ qua. Vì vậy dùng `max-age`.
- Cloudflare không xét header `Vary` khi cache. Vì vậy `Access-Control-Allow-Origin` phải là giá trị cố định.

**Cách làm trong code.**

1. Một hàm duy nhất tạo phản hồi công khai, `_public` trong [`app/db.py`](../app/db.py), dùng trong `cache_get`, `cache_put`, `cached`. Hàm này luôn tự thêm `Access-Control-Allow-Origin: *`: `CORSMiddleware` bỏ qua request không có `Origin`, và Cloudflare sẽ đưa bản thiếu header đó cho trình duyệt của người khác.

2. Giá trị cho từng endpoint:

| Endpoint | `Cache-Control` | Lý do |
| --- | --- | --- |
| `GET /shows`, `GET /events/{id}` đã publish | `public, max-age=2, stale-while-revalidate=30, stale-if-error=300` | Cũ 30 giây không sao. Máy chủ sập thì khách vẫn xem được 5 phút |
| `GET /shows/{id}/seats/status` | `public, max-age=2` | `requirements.md` hứa chậm nhất 2 giây |
| `GET /shows/{id}/seats` | `public, max-age=60` | Trang chỉ tải một lần, trạng thái ghế lấy từ `/seats/status` ([6.4](#64-tách-trạng-thái-ghế-khỏi-sơ-đồ-ghế)) |
| `GET /config` | `public, max-age=60` | Trang nào cũng hỏi, để ghi địa chỉ hỗ trợ ở chân trang |
| Ảnh ở `media.<domain>` | `public, max-age=31536000, immutable` | Tên file không bao giờ dùng lại |
| **Mọi thứ khác**, gồm cả lỗi và sự kiện chưa publish | `no-store` | Middleware ở [5.1](#51-log-có-cấu-trúc-và-mã-request) tự thêm nếu thiếu |

   Bản trong Redis cũng sống 2 giây, nên dữ liệu khách thấy có thể cũ tới 4 giây: 2 ở Redis cộng 2 ở Cloudflare. Muốn giữ đúng lời hứa 2 giây thì đặt `CACHE_TTL_SECONDS=1`.

**Cách làm ở Cloudflare.**

3. Caching → Cache Rules → một luật:
   - Điều kiện (khách gọi API ở tên miền của trang web, nên phải có cả tên đó): `http.host in {"<domain>" "api.<domain>"} and http.request.method eq "GET" and (http.request.uri.path in {"/api/v1/shows" "/api/v1/config"} or http.request.uri.path wildcard "/api/v1/shows/*/seats*" or http.request.uri.path wildcard "/api/v1/events/*")`
   - Cache eligibility: **Eligible for cache**.
   - Edge TTL: **Use cache-control header if present, bypass cache if not**. Đừng chọn "Ignore cache-control": khi đó gói Free buộc tối thiểu 2 giờ.
   - Browser TTL: **Respect origin**. Theo tài liệu Cloudflare, thiếu dòng này thì Browser Cache TTL chung của tên miền (4 giờ) thay cho `max-age=2`, và trình duyệt giữ sơ đồ ghế cũ tới 4 giờ.
   File của trang web trong `/assets/` không cần luật: Cloudflare tự cache theo đuôi file, và tên file đổi mỗi khi nội dung đổi.
4. Bật Smart Tiered Cache, để các trung tâm dữ liệu hỏi nhau trước khi hỏi máy chủ của bạn. Tắt Always Online: khi nó bật, Cloudflare bỏ qua `stale-while-revalidate`.

**Kiểm tra.**
- [x] `test_only_public_pages_may_be_cached`: đúng header ở từng endpoint, cả lúc mới dựng lẫn lúc lấy từ Redis; 404 và sự kiện nháp là `no-store`.
- [x] Trên staging. Ngày 24/12/2026: đúng như ghi chú ở từng dòng.

```bash
U=https://api-staging.<domain>/api/v1
cloudflared access login --quiet "$U/shows"                   # staging nằm sau Access; ở production thì bỏ dòng này và mọi chỗ có $T
T=$(cloudflared access token --app="$U/shows")
h() { curl -s -o /dev/null -D - -H "cf-access-token: $T" "$1"; }   # không dùng curl -I: API trả 405 cho HEAD, và luật ở trên chỉ áp dụng cho GET
for i in 1 2 3; do h "$U/shows" | grep -i cf-cache-status; done     # MISS hoặc EXPIRED, rồi HIT, HIT
sleep 3; h "$U/shows" | grep -iE 'cf-cache-status|^age'       # UPDATING, age nhỏ, không tăng mãi
h "$U/events/00000000-0000-0000-0000-000000000000" | grep -iE '^HTTP|cf-cache'   # 404, và không bao giờ HIT
```

- [x] Giữ một ghế, đợi 5 giây, xem lại sơ đồ: ghế đã `HELD`. Ở staging ngày 24/12/2026: người khác thấy sau 0,7 giây ở `/seats/status` và 0,4 giây ở `/seats`; khi khách trả ghế thì sau 1,2 và 0,7 giây. Đọc liên tục khoảng 15 giây, bản `/seats/status` cũ nhất là 2,0 giây.
- [x] Duyệt một sự kiện mới: trang sự kiện mở được trong vòng 5 giây, kể cả khi trước đó đã có người mở và nhận 404. Ở staging ngày 24/12/2026: 404 là `BYPASS`, trang mở được 0,1 giây sau khi sự kiện thành `PUBLISHED`. Sự kiện thử được thêm thẳng vào DB ở trạng thái đó, không qua nút duyệt.

**Đạt khi** bốn mục trên đúng.

**Kết quả (19/12/2026).** Phần code (bước 1 và 2) xong: 203 test đạt, coverage 96,56%.
- Cloudflare đưa cùng một bản cho mọi người, nên test gọi từng trang hai lần: lần đầu không có `Origin`, lần sau từ Redis, có `Origin` lạ và cookie. Cả hai lần đều phải là `*`.
- `CACHE_TTL_SECONDS=0` tắt luôn cache ở CDN và trình duyệt: mọi trang trả `no-store`.
- Đã thử ngược: bỏ header CORS, bản lấy từ Redis thiếu `stale-*`, cache cả sự kiện nháp, cho sơ đồ ghế cũ 30 giây, tắt cache mà vẫn trả `public`, lỗi không có `no-store`. Lần nào test cũng hỏng.

**Kết quả trên staging (24/12/2026).** Bước 3 và 4 xong.
- Gói Free nhận `max-age=2` do máy chủ gửi, nên không cần `proxy_cache` của nginx.
- Cả bốn endpoint công khai: `MISS`, rồi `HIT`. Quá 2 giây thì trang show và trang sự kiện là `UPDATING` (trả ngay bản cũ, lấy bản mới ở phía sau), còn sơ đồ ghế là `EXPIRED` (chờ bản mới).
- 10 kết nối mở liên tục một trang sự kiện trong 8 giây: 716 câu trả lời, 5 request tới nginx. Cache đỡ 99%; mục tiêu trong `requirements.md` là 90%.
- Sơ đồ ghế không ai xem trong 38 giây, rồi 40 khách mở cùng lúc: 1 `EXPIRED`, 39 `HIT`, không ai nhận bản cũ.
- Người chưa đăng nhập Access vẫn nhận 302, kể cả với trang đang có trong cache.

### 4.6 Deploy tự động và quay lui

🔴 · 1 ngày · sau 2.2, 4.2

**Vì sao thay từng bản.** Đo với 200 request mỗi giây:

| Cách | Request lỗi |
| --- | --- |
| `docker compose up -d` thay cả hai bản cùng lúc | 343 trên 4.000 (502) |
| Thay `api_a`, đợi khoẻ, rồi mới thay `api_b` | 0 trên 8.000 |

**Cách làm.**
1. Dùng [`ops/deploy.sh`](../ops/deploy.sh), [`deploy.yml`](../.github/workflows/deploy.yml) và [`release.yml`](../.github/workflows/release.yml).
2. Tạo một cặp khoá SSH riêng cho mỗi môi trường: `ssh-keygen -t ed25519 -N '' -f deploy_staging`.
3. Trên máy chủ, trong `~deploy/.ssh/authorized_keys`, gắn khoá vào **đúng một lệnh**:

```text
command="/srv/eventhub/ops/deploy.sh",restrict ssh-ed25519 AAAA... github-actions
```

   Lộ khoá này thì kẻ gian cũng chỉ chạy được `deploy.sh` với một commit đã nằm trên `main`.

4. Trên GitHub → Settings → Environments, tạo `staging` và `production`:

| | `staging` | `production` |
| --- | --- | --- |
| Required reviewers | Không | **Bạn** |
| Deployment branches | `main` | `main` |
| Secret `DEPLOY_SSH_KEY` | Khoá staging | Khoá production |
| Secret `DEPLOY_TARGET` | `deploy@<địa chỉ Tailscale của staging>` | `deploy@<IP production>` |
| Secret `DEPLOY_KNOWN_HOSTS` | Kết quả `ssh-keyscan -t ed25519 <IP>`, đã so với dấu vân tay xem trên máy chủ | Tương tự |
| Secret `PUBLIC_URL` | `https://api-staging.<domain>` | `https://api.<domain>` |
| Variable `TAILSCALE_CLIENT_ID`, `TAILSCALE_AUDIENCE` | Lấy ở bước 5 | Để trống: VPS có cổng SSH công khai |

   Chỉ `DEPLOY_SSH_KEY` là bí mật thật. Ba giá trị kia cũng lưu dạng secret vì repo công khai thì log của Actions cũng công khai, và GitHub chỉ che secret.

5. **Đường vào staging.** Máy ở nhà không có cổng SSH công khai, nên workflow vào mạng Tailscale trước. Mỗi lần chạy, GitHub cấp cho nó một danh tính ngắn hạn (OIDC) và Tailscale nhận danh tính đó, nên không phải lưu khoá nào.
   - Tailscale → Access controls: thêm `tag:ci`, chỉ cho nó tới cổng 22 của máy staging. `*` ở `src` gồm cả máy gắn tag, nên phải đổi thành `autogroup:member`. Phần `tests` khiến Tailscale từ chối lưu nếu luật mở rộng hơn thế.

```json
"tagOwners": {"tag:ci": ["autogroup:admin"]},
"grants": [
    {"src": ["autogroup:member"], "dst": ["*"], "ip": ["*"]},
    {"src": ["tag:ci"], "dst": ["<địa chỉ staging>"], "ip": ["tcp:22"]},
],
"tests": [{"src": "tag:ci", "accept": ["<địa chỉ staging>:22"], "deny": ["<địa chỉ staging>:80", "<một máy khác>:22"]}],
```

   - Tailscale → Settings → Trust credentials → Credential → OpenID Connect: Issuer GitHub, scope Auth Keys (Write), tag `tag:ci`. Subject là `repo:<owner>@<mã số>/<repo>@<mã số>:environment:staging`; phần đứng trước `:environment` lấy bằng `gh api repos/<owner>/<repo>/actions/oidc/customization/sub`. Repo tạo trước 15/7/2026 thì không có mã số.
6. Sau lần build đầu tiên, đổi gói image trên GHCR thành công khai, để máy chủ tải về mà không cần đăng nhập.
7. `IMAGE_OWNER` trong `.env` là tên tài khoản GitHub, viết thường.
8. Khi máy chủ đã sẵn sàng, thêm biến cấp repo (Settings → Secrets and variables → Actions → Variables) `DEPLOY_STAGING` bằng `true`, rồi sau này `DEPLOY_PRODUCTION`. Chưa có biến thì workflow chỉ build image và bỏ qua phần deploy, nên merge vào `main` không bị đỏ. Production chỉ chạy sau khi staging thành công.

**Luồng hoạt động:** merge vào `main` → CI → build hai image gắn mã commit, `eventhub:<commit>` cho API và `eventhub:web-<commit>` cho trang web → staging → kiểm tra `/health/live` trả đúng mã → **chờ bạn bấm duyệt** → production.

**Quay lui:** Actions → deploy → Run workflow → chọn nhánh **`main`** (GitHub chọn sẵn `dev`, mà luật của môi trường chỉ cho `main`: để nguyên thì bị từ chối ngay) → điền mã commit cũ. Từ dòng lệnh: `gh workflow run deploy.yml --ref main -f sha=<mã commit>`. Không build lại, nên mất khoảng một phút. `deploy.sh` nhận ra đó là commit cũ hơn bản đang chạy và bỏ qua migration, vì Alembic của bản cũ không biết các migration mới và sẽ báo lỗi. Điều kiện để code cũ chạy được với DB mới nằm ở [4.7](#47-migration-không-gây-gián-đoạn).

**Kiểm tra trên staging.**
- [x] Merge một thay đổi nhỏ: từ lúc merge tới lúc staging chạy bản mới dưới 10 phút, đúng mục tiêu trong `requirements.md`.
- [x] Chạy k6 nhẹ (50 request mỗi giây) trong lúc deploy: 0 lỗi.
- [x] Merge một bản cố ý hỏng (`raise RuntimeError` trong `app/main.py`, chỉ khi `SENTRY_ENVIRONMENT` là `staging`) **kèm một migration**: workflow đỏ, `/health/live` vẫn trả mã **cũ**, API vẫn chạy.
- [x] Quay lui bằng tay về bản trước, khi giữa hai bản có một migration: thành công.
- [x] `ssh -i deploy_staging deploy@<IP> 'cat /etc/passwd'`: chỉ nhận được dòng hướng dẫn cách dùng.

**Đạt khi** cả năm mục đúng.

**Kết quả trên staging (24/12/2026).** Cả năm mục đúng. Trong mỗi lần deploy, k6 gửi 50 request mỗi giây (xem trang, giữ ghế, trả ghế). Sau mỗi lần, `check.sql` đều bằng 0 và không container nào tự khởi động lại.

| Lần deploy | Diễn biến | Request lỗi |
| --- | --- | --- |
| Merge một thay đổi (PR #19) | Bản mới trả lời sau 4 phút 47 giây kể từ lúc merge: CI gần 4 phút, build 30 giây, `deploy.sh` 43 giây | 0 trên 4.748 |
| Quay lui về bản trước đó hai migration | 64 giây, DB giữ nguyên bản mới | 0 trên 3.874 |
| Trở lại bản mới | 58 giây | 0 trên 3.550 |
| Merge bản cố ý hỏng kèm một migration (PR #20) | Migration chạy, `api_a` mới không khởi động được, `deploy.sh` nhận ra sau 5 giây và đưa bản cũ trở lại; cả lần chạy hết 27 giây. Workflow đỏ, `production` bị bỏ qua, `/health/live` luôn trả mã cũ | 0 trên 4.302 |
| Merge bản gỡ phần hỏng (PR #22) | Bản mới trả lời sau 4 phút 46 giây | 0 trên 4.837 |

**Từ khi có website (25/12/2026).** Tải 61 request mỗi giây, khoảng một phần sáu là trang chủ và file JavaScript của nó; `deploy.sh` chạy khoảng một phút.

| Lần deploy | Request lỗi |
| --- | --- |
| PR #37, kèm một migration | API: 0 trên khoảng 6.460. Website: 10 trong khoảng 2 giây, 9 lần file JavaScript trả 404 và 1 trang chủ trả 503 |
| PR #39 | 0 trên 8.831, chậm nhất 1,05 giây |
| PR #42 | 0 trên 7.838 |

- **Lỗi 404** xảy ra khi trang lấy từ bản website mới còn file của nó được hỏi ở bản cũ. `proxy_next_upstream … http_404` cho nginx hỏi bản còn lại. PR #37 chưa có lợi gì từ dòng đó, vì `deploy.sh` nạp lại cấu hình nginx ở bước cuối; PR #39 là lần đầu có nó.
- **Lỗi 503** là một request đang chờ ở địa chỉ cũ của bản vừa tắt đúng lúc nginx nhận danh sách địa chỉ mới. nginx 1.30 khi đó trả `no live upstreams` chứ không thử bản còn lại. Có thể còn gặp một hai lần mỗi lượt deploy; khách tải lại trang là được. Chưa vá, vì phải hỏi lại qua `error_page` cho một lỗi rất hiếm.
- Tab mở từ trước khi deploy mà hỏi một file không bản nào còn thì nhận 404 kèm `no-store`, và website tự tải lại trang.

- Bản hỏng phải là bản **CI không thấy được**. CI có khởi động thử image, nên một dòng `raise RuntimeError` trơn sẽ bị chặn từ trước khi deploy.
- Migration rỗng `f8754100da74` của lần thử đó phải giữ lại mãi, vì DB của staging đang ở đúng bản đó.
- Với khoá của GitHub, mọi lệnh khác (đọc file, mở shell, thêm `; id` sau mã commit) chỉ nhận dòng hướng dẫn cách dùng; mở đường hầm và chép file đều bị từ chối.
- Log công khai của workflow không có tên hay địa chỉ của máy chủ, kể cả khi deploy hỏng.

**Kết quả trên máy dev (19/12/2026).** Script và hai workflow đã nằm trong repo. Đã thử trên máy dev bằng một máy chủ thu nhỏ: SSH thật với khoá chỉ chạy được một lệnh, registry riêng, trọn cụm `compose.prod.yml`, tải 50 request mỗi giây (cả đọc lẫn ghi) trong lúc deploy:

| Tình huống | Kết quả |
| --- | --- |
| Deploy bản mới | 21 giây, 0 lỗi trên 1.045 request, kể cả khi bản đó đổi cấu hình Postgres và Redis |
| Bản hỏng kèm một migration | Tự về bản cũ sau 13 giây, 0 lỗi trên 665 request |
| Quay lui qua một migration | 20 giây, 0 lỗi trên 979 request, không chạy migration |
| Hai lần deploy cùng lúc | Lần sau bị từ chối |
| Lệnh lạ, mã rút gọn, commit chưa vào `main` | Bị từ chối, máy chủ không đổi |
| `.env.app` sai mật khẩu DB | Dừng ở `api_a`, tắt nó, `api_b` phục vụ tiếp. Khoảng 110 request lỗi trong 16 giây phát hiện, sau đó hết |

Sửa so với bản mẫu, mỗi điểm có test trong `tests/test_deploy.py`:
- **`--no-deps` khi chạy migration.** Không có nó, Compose dựng lại cả Postgres và Redis nếu cấu hình của chúng đã đổi. Đã gặp thật: Postgres khởi động lại giữa lúc có tải, 63 request lỗi 500. Vì vậy `deploy.sh` **không** áp dụng thay đổi của Postgres, Redis, cloudflared, Alloy: chạy tay `docker compose up -d <dịch vụ>` vào lúc vắng khách.
- **Bản vá của image người khác làm.** nginx, Redis, cloudflared và Alloy ghim theo digest trong `compose.prod.yml`, nên không tự đổi, và cũng không tự được vá. Dependabot mở PR khi có bản mới; `scan.yml` quét mọi image vào sáng thứ Hai và gửi email khi có lỗi đã có bản vá. nginx theo mỗi lần deploy; phần còn lại làm tay, mỗi tháng một lần và mỗi khi `scan` đỏ, vào lúc vắng khách: `docker compose build --pull postgres`, rồi `docker compose up -d postgres redis cloudflared alloy docker_api`.
- **Kiểm tra `/health/ready` sau khi thay mỗi bản API.** Healthcheck của Docker chỉ hỏi app còn sống không, nên sai mật khẩu DB thì cả hai bản đều bị thay.
- **Chỉ deploy commit đã nằm trên `main`.**
- **Danh sách bản API đọc từ `compose.prod.yml` của chính commit đang deploy** (23/12/2026). Trước đó nó nằm cứng trong script, nên quay lui về một commit có ít bản API hơn sẽ hỏng.
- **Chỉ dọn image của EventHub** (theo nhãn trong `Dockerfile`). Bản mẫu xoá image không dùng của mọi dự án trên máy.

Ba điều cần nhớ:
- **Máy chủ chạy `deploy.sh` của bản đang chạy, không phải của bản sắp deploy.** Thêm một dịch vụ mới vào cụm thì lần deploy đầu chưa khởi động nó: chạy lại workflow với cùng mã commit.
- **Đừng `git revert` một commit có migration theo cách xoá luôn file migration.** DB đã ở bản mới, Alembic báo `Can't locate revision` và mọi lần deploy sau đều hỏng (hệ thống vẫn chạy bản cũ). Giữ file migration, chỉ sửa code.
- Bản nào đổi image hoặc cấu hình container của nginx thì khách mất kết nối khoảng một giây lúc nginx được dựng lại.

Từ 24/12/2026 staging tự deploy qua Tailscale. Chạy tay vẫn được khi GitHub hoặc Tailscale hỏng: `./ops/deploy.sh <mã commit>` trên máy đó, bằng user `deploy`.

**Staging (21/12/2026).** Đã chạy tay `./ops/deploy.sh <mã commit>` bằng user `deploy`: deploy commit merge của PR #10, rồi chạy lại vài lần với chính commit đang chạy để nạp `.env.app` mới. Lần nào cũng thay lần lượt `api_a`, `api_b`, `worker` và in `deployed`.
- Đổi `.env.app` thì chạy lại `deploy.sh` với commit trong `.release`: Compose thấy cấu hình đổi và dựng lại từng bản một, không chạy migration.
- Chỉ chạy `deploy.sh` khi workflow `deploy` trên `main` đã build xong image. Chạy sớm hơn thì script không tải được image và tự quay về bản cũ.
- **Lần đầu deploy commit có thêm bản API** (từ hai lên bốn, 23/12/2026): chạy `deploy.sh` **hai lần** với cùng mã commit. Lần đầu vẫn là script cũ, chỉ biết `api_a` và `api_b`; lần hai mới khởi động `api_c` và `api_d`. Giữa hai lần hệ thống vẫn bán bình thường, vì nginx bỏ qua tên chưa có trong DNS. Sau đó chạy `docker compose up -d alloy` để Alloy đọc cấu hình mới.
- `deploy.sh` không dựng lại Postgres. Khi `ops/postgres/` đổi, chạy tay `docker compose build postgres && docker compose up -d --no-deps postgres`; Postgres khởi động lại trong vài giây.

### 4.7 Migration không gây gián đoạn

🔴 · 0,5 ngày

**Vì sao.** Migration chạy **trước** khi thay container, nên trong vài giây code cũ chạy với DB mới. Nếu bản mới hỏng và phải quay về bản cũ thì tình trạng đó kéo dài. DB mới phải luôn dùng được với code cũ.

**Cách làm.** Đã ghi thành mục 8 "Migration rules" trong `data-model.md` (21/12/2026). Tóm tắt:

1. **Thêm trước, xoá sau.** Đổi tên hay xoá cột cần ba lần deploy: thêm cột mới và ghi cả hai; chuyển sang đọc cột mới; xoá cột cũ.
2. **Cột mới phải có giá trị mặc định hoặc cho phép NULL.**
3. **Index trên bảng lớn** (`holds`, `hold_seats`, `show_seats`, `orders`, `payment_events`, `outbox`, `tickets`, `users`) phải tạo không khoá:

```python
def upgrade() -> None:
    with op.get_context().autocommit_block():
        # The build waits for transactions older than itself; that wait blocks no query.
        op.execute("SET lock_timeout = 0")
        op.create_index("ix_orders_...", "orders", ["..."], postgresql_concurrently=True)
        op.execute("SET lock_timeout = '3s'")
```

4. **Migration bỏ cuộc sau 3 giây chờ khoá.** `migrations/env.py` đặt `lock_timeout = 3s` cho mọi kết nối của migration, nên không file nào phải tự viết. Thà migration thất bại còn hơn chặn mọi giao dịch.
5. **Không deploy có migration** từ 24 giờ trước tới khi kết thúc một đợt mở bán.
6. Ràng buộc mới trên bảng lớn: `ADD CONSTRAINT ... NOT VALID` trước, `VALIDATE CONSTRAINT` sau, trong `autocommit_block()` hoặc ở lần deploy sau. Alembic chạy mọi migration của một lần deploy trong cùng một transaction, nên khoá của bước đầu sẽ kéo dài sang bước sau.
7. **Không bao giờ xoá một file migration đã deploy**, kể cả khi `git revert` ([4.6](#46-deploy-tự-động-và-quay-lui)).
8. **API cũng thêm trước, xoá sau.** Trang web đã mở trên máy khách vẫn chạy code của bản cũ, có khi nhiều giờ. Một trường hay một endpoint mà trang web đang dùng thì bản này chỉ được thôi dùng, bản sau mới được xoá. Đổi nghĩa một trường thì thêm trường mới.

**Chạy thử ngày 21/12/2026**, trên Postgres 18 ở máy dev:
- Một transaction giữ khoá đọc trên `users`, rồi chạy `alembic downgrade -1` (cần `ALTER TABLE users`): migration bỏ cuộc sau 3 giây với `lock timeout`, DB vẫn ở `head`. Trước khi sửa, migration ở CI và production không có giới hạn này và sẽ chờ mãi; ở dev nó thừa hưởng 5 giây từ role `eventhub`.
- Bản mẫu ban đầu ở trên dùng `if_not_exists=True` và giữ 3 giây cho cả lúc tạo index. Chạy thử thì hỏng: `CREATE INDEX CONCURRENTLY` phải chờ mọi transaction cũ hơn nó (như transaction worker giữ lúc gửi email), và với 3 giây thì nó thất bại, để lại một index `INVALID`. Lần chạy lại với `if_not_exists=True` sẽ bỏ qua index hỏng đó. Vì thế trong khối autocommit đặt `lock_timeout = 0`: lúc chờ, nó không chặn đọc hay ghi.
- Migration mẫu ở trên, chạy thật bằng Alembic trong lúc một transaction cũ còn mở: chờ 7 giây rồi xong, index hợp lệ, `downgrade` xoá được.

**Kiểm tra.**
- [x] CI lùi toàn bộ migration về `base` rồi tiến lại (đã có ở 2.2).
- [x] `test_migrations_give_up_on_a_lock_after_3_seconds`: mọi kết nối của migration có `lock_timeout = 3s`.
- [x] Trên staging, chạy bài k6 trong lúc thêm một index vào `orders`: p95 của `POST /orders` không đổi.
  - 24/12/2026: 98.000 đơn, 1.000 khách mỗi lượt. p95 là 14,5 ms trước, 14,4 ms trong, 14,5 ms sau. Chạy thẳng câu `CREATE INDEX CONCURRENTLY` thay vì qua Alembic; mỗi lần tạo mất 0,2 giây, 17 đơn tạo đúng lúc đó chậm nhất 12 ms.

**Đạt khi** quy tắc đã ghi vào `data-model.md`, và hai migration index hiện có được ghi chú là chỉ an toàn khi bảng còn nhỏ.

### 4.8 Sao lưu và khôi phục

🔴 🧪 · 1 ngày

**Vì sao.** README chấp nhận mất tới 24 giờ dữ liệu. Với hệ thống nhận tiền thật thì không được: tiền đã vào ngân hàng mà đơn và vé biến mất. Cách dưới đây giảm còn khoảng 1 phút, với chi phí gần bằng 0.

**Cần có.** Bucket R2 riêng `eventhub-backup`, và một token chỉ có quyền với bucket này, không dùng chung với token ảnh.

**Cách làm.**
1. Image Postgres có sẵn pgBackRest và cấu hình ở [C.5](#c5-postgres-và-pgbackrest). Postgres đẩy nhật ký ghi (WAL) lên R2 liên tục, chậm nhất mỗi 60 giây. File được mã hoá **trước** khi rời máy.
2. Điền các biến `PGBACKREST_*` trong `.env.postgres` ([Phụ lục B](#phụ-lục-b-biến-môi-trường)). **Lưu `CIPHER_PASS` ở trình quản lý mật khẩu.** Mất nó là mất mọi bản sao lưu.
3. Khởi tạo một lần:

```bash
pb() { docker compose exec -T -u postgres postgres pgbackrest --stanza=main "$@"; }
pb stanza-create && pb check && pb --type=full backup
```

4. Lịch chạy, đặt bằng `sudo crontab -u deploy -e` (giờ UTC; 19:00 UTC là 2 giờ sáng ở Việt Nam):

```text
0 19 * * 0   cd /srv/eventhub && docker compose -f compose.prod.yml exec -T -u postgres postgres pgbackrest --stanza=main --type=full backup
0 19 * * 1-6 cd /srv/eventhub && docker compose -f compose.prod.yml exec -T -u postgres postgres pgbackrest --stanza=main --type=diff backup
```

   `compose.prod.yml` bắt buộc có `TAG`, nên thêm dòng `TAG=unused` vào `.env`. `deploy.sh` ghi đè giá trị này bằng mã commit thật. Giữ 4 bản đầy đủ, tức 4 tuần.

5. 🟡 **Bản sao thứ hai, độc lập.** Mỗi ngày `pg_dump` một file đặt tên theo ngày, mã hoá, đẩy sang bucket `eventhub-dumps` có **Bucket Lock** 30 ngày. Kẻ chiếm được máy chủ cũng không xoá được. Đừng bật Bucket Lock cho bucket của pgBackRest: nó phải ghi đè file `backup.info` mỗi lần sao lưu, và sẽ hỏng.

**Khôi phục** về một thời điểm, ngay trên máy đang chạy. Các lệnh này đã chạy đúng ở staging. Chúng chép dữ liệu hỏng ra một volume dự phòng, rồi khôi phục vào **chính volume đang dùng**:

```bash
cd /srv/eventhub && export TAG=$(cat .release)
docker compose stop api_a api_b api_c api_d worker
# Postgres còn chạy thì đẩy nốt WAL cuối lên R2, rồi chờ lệnh thứ hai in ra tên bằng hoặc lớn hơn lệnh đầu
docker compose exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "select pg_walfile_name(pg_switch_wal())"'
docker compose exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "select last_archived_wal from pg_stat_archiver"'
docker compose stop postgres
docker volume create eventhub-prod_postgres_before_restore
docker compose run --rm --no-deps -T -v eventhub-prod_postgres_before_restore:/copy \
  --entrypoint cp postgres -a /var/lib/postgresql/. /copy/
docker compose run --rm --no-deps -T --entrypoint gosu postgres postgres \
  pgbackrest --stanza=main --delta --type=time '--target=2026-12-20 12:34:00+00' --target-action=promote restore
docker compose up -d postgres   # rồi chờ "select pg_is_in_recovery()" trả f
```

Sau đó làm theo [D.6](#d6-khôi-phục-dữ-liệu) để đối soát lại với SePay, rồi mới mở lại app: `docker compose up -d --no-deps --wait api_a api_b api_c api_d worker`. **Giữ volume dự phòng** tới khi chắc chắn.

Đừng khôi phục sang một volume tên khác rồi trỏ compose sang đó, như bản trước của mục này. `deploy.sh` luôn chạy với `compose.prod.yml` lấy từ git, nên lần deploy hoặc `docker compose up` kế tiếp sẽ âm thầm đưa Postgres về volume cũ, tức là về DB hỏng.

Trên **máy mới**, volume còn trống, nên phải tạo thư mục trước. Lệnh `restore` này đã chạy đúng trên máy dev, chưa thử trên một VPS mới:

```bash
docker volume create eventhub-prod_postgres
docker run --rm --env-file .env.postgres -v eventhub-prod_postgres:/var/lib/postgresql --entrypoint sh eventhub-postgres:18 -c "
  install -d -o postgres -g postgres -m 700 /var/lib/postgresql/18/docker &&
  gosu postgres pgbackrest --stanza=main --type=time --target='2026-12-20 12:34:00+00' --target-action=promote restore"
```

**Diễn tập ngày 21/12/2026** trên máy dev, bằng đúng `ops/postgres/` của repo và các lệnh ở trên, với MinIO có TLS thay cho R2:
- **Lỗi tìm thấy:** `stanza-create` thất bại với `role "postgres" does not exist`. pgBackRest kết nối bằng user `postgres`, mà image tạo `POSTGRES_USER`, ở đây là `eventhub`. Làm đúng theo các bước trên VPS cũng sẽ hỏng ở đây, và không có bản sao lưu nào. Đã sửa: `pg1-user=eventhub` trong `pgbackrest.conf`. Lần thử ngày 13/12 chạy trong một bản clone tạm, không trên file của repo.
- Dữ liệu là bản chép của `eventhub_bench`: 553 MB, 202.000 đơn, 400.000 vé. Sao lưu đầy đủ mất 3 giây.
- Ghi thêm 10 dòng sau bản sao lưu, lấy mốc thời gian, ghi thêm 5 dòng, rồi xoá hết vé. Không ép đẩy WAL: chờ 70 giây để `archive_timeout=60` tự đẩy, như ở production.
- Khôi phục về mốc bằng lệnh `restore` cho máy mới ở trên, vào một volume mới, rồi trỏ compose sang volume đó: đúng 202.000 đơn, 400.000 vé, 10 dòng ghi trước mốc còn đủ, 5 dòng ghi sau mốc không có. DB nhận ghi bình thường.
- Từ lúc xoá tới lúc DB nhận ghi lại: 74 giây, trong đó 70 giây là cố ý chờ WAL. Riêng phần khôi phục khoảng 4 giây. Đây **không** phải RTO thật: R2 ở xa, dữ liệu thật lớn hơn, và còn thời gian người phát hiện sự cố.
- File trên kho đã được mã hoá: `backup.info` bắt đầu bằng `Salted__`, `pgbackrest info` báo `cipher: aes-256-cbc`.
- Chỉ khác lệnh ở trên một chỗ: `docker run` của bước khôi phục cần thêm `--network` để gặp MinIO trong mạng của Docker. R2 nằm trên internet nên không cần.
- **Lỗi tìm thấy ở staging, 21/12/2026:** với R2 thật, `stanza-create` báo `[095] unable to verify certificate`. Image Postgres không có `ca-certificates`, vì gói này chỉ là gợi ý của `pgbackrest` và bị `--no-install-recommends` bỏ qua. Buổi diễn tập không thấy lỗi, vì MinIO dùng chứng chỉ riêng. Đã thêm gói vào `ops/postgres/Dockerfile`; CI build image này và gọi một kho S3 công khai bằng khoá giả: phải nhận 403, không phải lỗi chứng chỉ.

**Kiểm tra.** Bản sao lưu chưa từng khôi phục thử thì coi như chưa có.
- [x] Trên staging: ghi lại số đơn và giờ hiện tại, xoá bảng `tickets`, khôi phục về trước đó một phút. Số vé và số đơn khớp.
- [x] Bấm giờ từ lúc "hỏng" tới lúc bán lại được. Đó là RTO thật, ghi vào README. Mục tiêu: dưới 60 phút.
- [ ] Dựng lại toàn bộ trên **một VPS mới hoàn toàn**, chỉ dùng repo, trình quản lý mật khẩu và R2.
- [ ] Đặt lịch lặp lại bài này mỗi 3 tháng.

**Đạt khi** ba mục đầu đúng, README ghi RPO khoảng 1 phút và RTO đã đo.

**Kết quả trên staging (21/12/2026).** Bucket `eventhub-backup-staging`, với một token chỉ có quyền Object Read & Write trên bucket đó. Sau khi sửa lỗi chứng chỉ ở trên: `stanza-create`, `check` và bản full đầu tiên đều đạt; DB 31 MB, trên R2 còn 3,7 MB sau khi nén và mã hoá. WAL được đẩy lên đều.
- **Diễn tập khôi phục (22/12/2026, 0:39 giờ Việt Nam): đạt, RTO 86 giây.** DB 220 MB, vừa qua loạt đo tải ở [6.2](#62-đo-mốc-1000-khách-trên-staging): 270.017 khách, 22.922 đơn, 45.330 vé, 22.673 giao dịch. Xoá hết vé, rồi khôi phục từ R2 về một phút trước đó: cả bốn số khớp tuyệt đối, `check.sql` toàn số 0. Postgres dừng ngay trước lệnh xoá, sang timeline 2, và WAL của timeline mới lên R2 bình thường.
- 86 giây gồm: 3 giây dừng app và đẩy nốt WAL, 2 giây chép volume dự phòng, 3 giây tải bản sao lưu, 72 giây phát lại WAL, 7 giây mở lại app. Phần lớn là phát lại 4 giờ WAL kể từ bản sao lưu gần nhất, trong đó có cả loạt đo tải. Muốn RTO ngắn hơn thì chạy thêm một bản `--type=diff` ngay trước giờ mở bán. Chưa tính thời gian người phát hiện sự cố và bước đối soát ở D.6.
- Sau khi chắc chắn, xoá volume dự phòng của buổi diễn tập: `docker volume rm eventhub-prod_postgres_before_restore`.
- Cron chạy theo giờ của máy. Máy ở nhà để giờ Việt Nam, nên lịch là `0 2`, không phải `0 19` như ở bước 4.
- Đã chạy thử đúng lệnh của cron trong môi trường rỗng (`sudo -u deploy env -i PATH=/usr/bin:/bin sh -c '...'`): đạt.
- **Cron tự chạy đêm 24/12/2026: đạt.** Bản `diff` lúc 02:00 mất 17 giây, DB 716 MB sau các loạt đo tải, thêm 152 MB trên R2. WAL: 167 file đã gửi, 0 lỗi. Đêm 22 và 23 không có bản nào, vì 02:00 máy đang tắt và cron không chạy bù. VPS chạy liên tục nên không gặp chuyện này.
- Máy không gửi thư được, nên cron mà lỗi thì không ai biết. Vì vậy worker báo thay ([5.5](#55-cảnh-báo)): WAL không lên được R2, hoặc bản sao lưu gần nhất cũ quá 26 giờ.
- **Dung lượng.** R2 miễn phí 10 GB cho cả tài khoản, rồi tính tiền. Lúc 21:59 ngày 24/12/2026, kho sao lưu của staging chiếm 1,01 GB: WAL 0,85 GB, bản sao lưu 0,17 GB; ảnh chỉ 0,2 MB. Gần hết là WAL của các loạt đo tải, tự xoá sau 4 tới 5 tuần cùng bản đầy đủ cũ nhất; một ngày vắng thêm khoảng 16 MB. Vì vậy đo tải thì đo ở máy dev, trên staging chỉ đo khi cần. Đo lại trên máy chủ:

```bash
docker compose exec -T -u postgres postgres pgbackrest repo-ls --recurse --output=json < /dev/null 2> /dev/null | python3 -c '
import collections, json, sys
sizes = collections.Counter()
for path, item in json.load(sys.stdin).items():
    sizes[path.split("/")[0]] += item.get("size", 0)
for name in ("archive", "backup"):
    print(name, round(sizes[name] / 1e9, 2), "GB")'
```

### 4.9 Xoay khoá

🔴 · 0,25 ngày

**Cách làm.** Ghi bảng này vào sổ vận hành riêng của bạn, kèm ngày đổi gần nhất.

| Bí mật | Đổi thế nào | Ảnh hưởng |
| --- | --- | --- |
| `JWT_SECRET` | Sửa `.env.app`, deploy lại | **Mọi người bị đăng xuất**, mọi lượt chờ và quyền vào mua mất hiệu lực. Không bao giờ đổi trong lúc bán |
| `SEPAY_WEBHOOK_SECRET` | Đổi trên SePay rồi sửa `.env.app` ngay | Webhook trong khoảng giữa bị 401. SePay gửi lại trong khoảng 33 phút, và đối soát bù phần còn lại |
| `SEPAY_API_TOKEN` | Tạo key mới, sửa `.env.app`, xoá key cũ | Không, nếu làm đúng thứ tự |
| `SMTP_PASSWORD`, `S3_*`, `TURNSTILE_SECRET_KEY` | Như trên | Không |
| Mật khẩu Postgres | `ALTER ROLE ... PASSWORD` cho từng user, sửa `.env` và `.env.app`, khởi động lại | Gián đoạn vài giây |
| `REDIS_PASSWORD` | Xem dưới bảng | Lần bật đầu: hàng chờ trả 503 vài giây, lúc Redis khởi động lại |
| `DEPLOY_SSH_KEY` | Thêm khoá mới, sửa trên GitHub, xoá khoá cũ | Không |
| `PGBACKREST_REPO1_CIPHER_PASS` | **Không đổi.** Muốn đổi thì tạo kho sao lưu mới | Đổi trực tiếp là mất các bản cũ |

Đổi tất cả mỗi 12 tháng, và đổi ngay khi có người rời dự án hoặc nghi bị lộ.

**Mật khẩu Redis.** Làm lúc vắng khách, theo đúng thứ tự, để app luôn vào được Redis:

1. Chỉ khi đổi mật khẩu đã có: cho Redis nhận cả hai, bằng `docker compose exec redis redis-cli ACL SETUSER default '><mật khẩu mới>'`.
2. `.env.app`: `REDIS_URL=redis://default:<mật khẩu mới>@redis:6379/0`. Chạy `./ops/deploy.sh "$(cat .release)"`.
3. `.env`: `REDIS_PASSWORD=<mật khẩu mới>`. Chạy `docker compose up -d redis`. Redis khởi động lại, đọc lại dữ liệu từ đĩa, và từ đây chỉ nhận mật khẩu mới.
4. Kiểm tra: `/health/ready` trả `"redis":"ok"`, và `docker compose exec -e REDISCLI_AUTH= redis redis-cli dbsize` trả `NOAUTH`.

**Kiểm tra.** Trên staging, đổi thử `SEPAY_API_TOKEN` và `SMTP_PASSWORD` theo bảng.

**Đạt khi** bạn làm được cả hai trong 10 phút mà không có lỗi nào trong Sentry.

**Kết quả trên staging (24/12/2026).** Đã đổi `SEPAY_API_TOKEN` và `SMTP_PASSWORD` trong chưa tới 10 phút, không gián đoạn, không có dòng WARNING hay ERROR nào trong log.
- Thứ tự: tạo khoá mới ở SePay (Test mode → API Access) và Resend (quyền Sending access), chép `.env.app` thành `.env.app.cu`, sửa hai dòng, chạy `./ops/deploy.sh "$(cat .release)"`, kiểm tra, xoá khoá cũ, kiểm tra lại, xoá `.env.app.cu`.
- `deploy.sh` đổi lần lượt năm container trong khoảng 40 giây và không chạy migration.
- Trước khi xoá khoá cũ, thử từ trong container: gọi API của SePay, và để app gửi một email thật tới `delivered@resend.dev`. Đăng nhập SMTP được chưa có nghĩa là khoá được phép gửi từ tên miền của mình.
- SePay chỉ hiện khoá một lần, và danh sách có cả khoá của máy dev. So với `.env.app.cu` trước khi xoá, để không xoá nhầm.

### Cổng 4

- [ ] Staging chạy liên tục 7 ngày, không phải sửa tay.
- [x] Đã deploy ít nhất 5 lần bằng GitHub Actions, trong đó có một lần hỏng có chủ ý và một lần quay lui. Đủ 5 lần ngày 24/12/2026 ([4.6](#46-deploy-tự-động-và-quay-lui)).
- [ ] Đã khôi phục dữ liệu thành công trên máy mới.

---

## Giai đoạn 5: Theo dõi hệ thống

Mục đích: khi có sự cố, bạn biết **trước** khách, và tìm ra nguyên nhân trong vài phút.

### 5.1 Log có cấu trúc và mã request

🔴 🧪 · 0,5 ngày

**Vì sao.** API chưa cấu hình log, nên mọi dòng mức `INFO` bị bỏ. Ví dụ, `config.py` ghi "SMTP trống thì email được ghi ra log", nhưng chạy thử với uvicorn thì log không có gì. Cũng không có cách nào nối một lời phàn nàn của khách với dòng log tương ứng.

**Cách làm.**
1. File mới `app/observability.py`:
   - `configure()`: log ra `stdout` dạng JSON, gồm `time`, `level`, `logger`, `message`, `request_id`, `exception`. Cho log của uvicorn đi chung đường. Hạ `httpx` xuống `WARNING`, vì nó ghi mọi URL.
   - `RequestMiddleware`: lấy `X-Request-ID` do nginx tạo, trả lại trong phản hồi, đo thời gian, và thêm `Cache-Control: no-store` nếu phản hồi chưa có.
2. `app/main.py` gọi `configure()` khi import. `app/worker.py` gọi thay cho `logging.basicConfig`.
3. Không ghi vào log: email, tên, mật khẩu, token, mã vé, số tài khoản. Ghi ID của bản ghi là đủ. Dòng log cả nội dung email trong `mailer.py` chỉ giữ cho `APP_ENV=development`.

**Kiểm tra.**
- [x] `test_request_id_is_in_the_response_and_the_log`.
- [x] Trên staging: gọi một API, lấy `X-Request-ID`, tìm thấy đúng dòng đó ở cả log nginx lẫn log app.
- [x] `docker compose logs --since 1h | grep -iE '@gmail|eyJ'` không ra gì.
  - Staging, 24/12/2026: tìm mọi địa chỉ email và token trong khoảng 395.000 dòng log của chín container, gồm cả loạt đo tải và năm request cố tình mang email, token: 0 dòng. Chưa gồm đăng ký thật, vì CAPTCHA chặn script.

**Đạt khi** ba điều trên đúng.

**Kết quả (18/12/2026).** Code và test xong; chạy thử với uvicorn trên máy dev thấy log JSON, có cả log của uvicorn, và `?email=` không vào log. Khác kế hoạch ba chỗ:
- Mỗi request có một dòng log `GET /queue/{queue_token} 200 12ms`: ghi mẫu route, không ghi URL, vì URL có thể chứa token hàng chờ hoặc `?email=`. FastAPI 0.166 chỉ cho mẫu route không kèm `/api/v1`. Log truy cập của uvicorn bị tắt (Dockerfile đã có `--no-access-log`).
- Lỗi 500 do middleware ghi log kèm `request_id` và trả body `INTERNAL_ERROR`; handler `Exception` cũ trong `errors.py` bỏ đi, vì nó nằm ngoài middleware nên dòng log của nó không có mã request.
- `request_id` gắn vào bản ghi log lúc tạo (qua `setLogRecordFactory`), không phải lúc in, nên handler in chậm vẫn có đúng mã.

### 5.2 Sentry: báo lỗi mà không lộ dữ liệu khách

🔴 🧪 · 0,5 ngày

**Vì sao.** Hiện một lỗi 500 hay một lỗi trong worker chỉ nằm trong log, không ai biết.

**Cách làm.** `uv add sentry-sdk`, rồi trong `observability.configure()`:

```python
sentry_sdk.init(
    dsn=settings.sentry_dsn,
    environment=settings.sentry_environment,  # staging or production: both have APP_ENV=production
    release=settings.release,
    traces_sample_rate=settings.sentry_traces_sample_rate,
    # SDK 3 reports log.exception() only if asked, and the worker reports errors that way.
    integrations=[LoggingIntegration(event_level=logging.ERROR)],
    # The defaults send client addresses, request bodies and local variables, which here
    # means passwords, tokens and customers' names.
    data_collection={
        "user_info": False,
        "http_bodies": [],
        "stack_frame_variables": False,
        "http_headers": {"request": {"mode": "off"}},
    },
)
```

Hai điểm đã kiểm chứng bằng cách chạy SDK 3.0.2 với bộ thu giả:
- Mặc định, `log.exception()` **không** tạo báo cáo nào. Mọi lỗi của worker sẽ im lặng.
- Mặc định, báo cáo có IP của khách và giá trị mọi biến cục bộ. Với cấu hình trên thì không còn.

Lỗi nghiệp vụ (`AppError`, 4xx) không được gửi, nên không làm đầy gói miễn phí 5.000 lỗi mỗi tháng. Một lần ngừng dịch vụ cũng không: mỗi tiến trình báo một lỗi giống hệt nhiều nhất 15 phút một lần (`REPEAT_AFTER`), còn log giữ đủ. Trước 25/12/2026, đo ở máy dev: PostgreSQL ngừng thì worker báo khoảng 9.500 lỗi mỗi giờ; máy chủ mail ngừng với 300 email đang chờ thì 1.500 lỗi trong phút đầu. Hết hạn mức là không còn cảnh báo nào tới tháng sau (`test_an_outage_does_not_use_up_a_months_reports`). Vì vậy số lần trong Sentry không phải số khách gặp lỗi; muốn biết thì đếm trong log.

**Kiểm tra trên staging.**
- [x] Đổi `SEPAY_API_TOKEN` thành giá trị sai và chờ 10 phút: có báo cáo từ worker. Ngày 21/12/2026: `HTTPStatusError`, SePay trả 401.
- [x] Dừng Postgres 10 giây rồi gọi API: có báo cáo, đúng mã commit. Ngày 21/12/2026: `OperationalError` từ worker, `the database system is shutting down`.
- [x] Mở từng báo cáo, xem mục Request và Stack: không có email, IP, token, mật khẩu. Ngày 24/12/2026: gây lại đúng hai lỗi trên ở máy dev với cấu hình thật của `start_sentry()`, rồi xem trọn gói tin mà SDK định gửi. Không có email, số điện thoại, mật khẩu, token hay IP của khách; không có mục Request, không có biến cục bộ. Địa chỉ gọi SePay có trong thông báo lỗi, chỉ gồm ngày và loại giao dịch.

**Đạt khi** ba điều trên đúng, và báo cáo tới email hoặc điện thoại của bạn trong 2 phút. Ngày 24/12/2026: một lỗi thật ở staging lúc 12:57:28 (không nối được tới SePay trong chốc lát) có email ngay trong phút 12:57. Lỗi thử lúc 12:32:31 thì email ghi 12:34. Hai lỗi tới sát nhau thì lỗi sau nằm trong thư kế tiếp, chậm thêm vài phút.

**Kết quả (18/12/2026).** Code và test xong (`tests/test_observability.py`, với một transport giả giữ lại báo cáo). `SENTRY_DSN` bắt buộc khi `APP_ENV=production`; trống ở dev thì không gửi gì. Thêm so với kế hoạch:
- `data_collection` tắt thêm cookie, query string (`?email=`) và tham số SQL.
- Engine đặt `hide_parameters=True`: thông báo lỗi SQL, nên cả log, Sentry và `outbox.last_error`, không còn chứa giá trị của câu lệnh, như email hay hash mật khẩu. Lỗi của máy chủ mail cũng vậy (23/12/2026): `send_email` thay địa chỉ của khách bằng `<address>`, giữ lại mã lỗi và lý do.
- Mỗi báo cáo có tag `request_id`, nối sang dòng log của request đó.
- Đã thử ngược: bỏ `data_collection` thì IP khách và biến cục bộ lọt vào báo cáo, test hỏng; bỏ `event_level` thì lỗi của worker không được báo, test hỏng.

### 5.3 Kiểm tra từ bên ngoài

🔴 · 0,25 ngày

**Vì sao.** Máy chủ chết thì nó không tự báo được.

**Cách làm.**
1. **Uptime:** Sentry → Uptime Monitor (gói miễn phí có 1): `https://api.<domain>/health/ready`, mỗi phút. Ở staging phải dùng `/health/live`: đường dẫn kia nằm sau Cloudflare Access, nên monitor chỉ thấy trang đăng nhập và luôn báo xanh. Có production thì chuyển monitor này sang đó.
2. **Nhịp tim của worker:** Sentry → Cron Monitor (gói miễn phí có 1). Gắn vào việc quan trọng nhất là đối soát. **Đã làm** (21/12/2026) trong `app/worker.py`, ở chỗ khai báo lịch 60 giây của nó trong `JOBS`, chứ không gắn vào hàm, để test gọi thẳng `reconcile_payments()` không gửi nhịp nào:

```python
_HEARTBEAT = monitor(
    monitor_slug="reconcile-payments",
    monitor_config={
        "schedule": {"type": "interval", "value": 1, "unit": "minute"},
        "checkin_margin": 2, "max_runtime": 5, "failure_issue_threshold": 2,
    },
)
JOBS = [..., (_HEARTBEAT(reconcile_payments), 60), ...]
```

   Nhịp được gửi cả khi không có đơn nào quá hạn, nên lúc vắng khách không có báo động giả. Lần gửi đầu tiên tự tạo monitor trong Sentry nhờ `monitor_config`, nên không phải tạo tay. Đối soát mà lỗi thì nhịp báo `error`, và 2 lần liên tiếp cũng thành cảnh báo. Sentry chỉ ghi một nhịp lỡ sau `checkin_margin` phút, nên worker ngừng thì 3 tới 5 phút sau mới đủ 2 nhịp lỡ, rồi email mất thêm tới 4 phút. Ban đầu đặt 3 phút và 3 nhịp, thành 8 tới 10 phút chưa kể email (sửa ngày 24/12/2026). Đừng rút thêm: khi SePay treo, một lượt đối soát chờ tới 2 phút (`SEPAY_PATIENCE`) mà worker vẫn khoẻ. Test: `test_reconciliation_checks_in_with_sentry_every_run`. Không có `SENTRY_DSN` thì không gửi gì.

3. Docker tự khởi động lại worker khi nó thoát, nhưng **không** khởi động lại container chỉ vì `unhealthy`. Worker bị treo thì tự bỏ lượt chạy đó hoặc tự thoát ([1.4](#14-worker-mỗi-việc-một-vòng-lặp)). Worker không khởi động nổi thì chỉ mục 2 báo cho bạn biết.
4. **Cảnh báo:** Sentry → Monitors → Alerts, cho mọi issue của project, khi có issue mới **và** khi issue cũ tái phát (`A resolved issue regresses`). Sentry gộp mọi lần worker ngừng vào một issue, nên thiếu vế sau thì chỉ lần đầu có email. Luật mặc định của Sentry không có vế này. Xử lý xong một lỗi thì bấm **Resolve**: issue còn mở mà lỗi quay lại thì không có email nào, vì nó không mới cũng không tái phát.

**Kiểm tra trên staging.**
- [x] `docker compose stop worker`: có cảnh báo trong 10 phút (#143). Ngày 24/12/2026: dừng lúc 12:20:45, Sentry nhận ra lúc 12:25:00, email tới lúc 12:26. Trước đó cùng ngày, với 3 phút và 3 nhịp như cũ: dừng lúc 11:18:21, email tới lúc 11:31, quá chậm.
- [x] `docker compose stop cloudflared`: có cảnh báo trong 5 phút. Ngày 24/12/2026: dừng lúc 10:59:45, email tới lúc 11:03.

Khi thử, để worker dừng ít nhất 12 phút. Sentry gom email vài phút rồi mới gửi, và bỏ những issue đã hết lỗi trong lúc đó: lần thử đầu, worker chạy lại 46 giây sau khi Sentry nhận ra, và không có email nào.

**Đạt khi** cả hai cảnh báo tới điện thoại.

### 5.4 Số liệu và bảng theo dõi

🟡 · 1 ngày · file cấu hình đã qua `alloy validate`

**Cách làm.**
1. `uv add prometheus-client`. Các số liệu trong `app/observability.py`:

| Tên | Loại | Nhãn |
| --- | --- | --- |
| `http_request_seconds` | Histogram | `method` (kiểu lạ gộp thành `other`), `route` (mẫu đường dẫn, không phải URL thật), `status` |
| `worker_job_last_success_timestamp_seconds` | Gauge | `job` |
| `payments_total` | Counter | `outcome` |
| `holds_total` | Counter | `result`: `ok`, `seat_unavailable`, `limit`, `not_admitted`, `unpaid_holds` |
| `outbox_pending`, `outbox_failed`, `orders_flagged`, `payments_flagged` | Gauge | Worker cập nhật mỗi phút |
| `sales_invariant_violations` | Gauge | `check`: từng dòng trong [C.8](#c8-kiểm-tra-dữ-liệu) |

   `route` phải là mẫu như `/shows/{show_id}/seats`. Dùng URL thật thì mỗi show thành một chuỗi số liệu riêng, và gói miễn phí 10.000 chuỗi hết rất nhanh.

   `PAYMENTS.labels(outcome).inc()` gọi sau khi commit trong `sepay_webhook` và `_record_missing`, không phải trong `record_payment`, để giao dịch bị rollback không được đếm.

2. API có `GET /metrics`, worker mở cổng 9100. Cả hai chỉ thấy được từ mạng nội bộ của cụm.
3. Alloy ([C.7](#c7-alloy)) gom số liệu app, Postgres, Redis, máy chủ và log của mọi container, gửi về Grafana Cloud. Tạo user riêng cho việc giám sát: `CREATE ROLE monitor LOGIN PASSWORD '...'; GRANT pg_monitor TO monitor;`

   Alloy **không** được cầm `docker.sock`, cũng không được thấy ổ đĩa của máy chủ: ai có `docker.sock` là có quyền root, dù mount `:ro`. Nó hỏi Docker qua dịch vụ `docker_api` ([`docker-api.conf`](../ops/alloy/docker-api.conf)), chỉ được danh sách container và log; câu trả lời có biến môi trường của container thì proxy tự thay bằng ba trường Alloy cần. Thử ngày 24/12/2026 với Alloy v1.23.0: log vẫn về đủ, cả sau khi container khởi động lại; lệnh tạo container, chạy lệnh, chép file ra đều bị 403. Dung lượng đĩa đọc qua một thư mục của repo, nên chỉ có số của ổ chứa repo.
4. Ba bảng theo dõi:
   - **Sức khoẻ:** request mỗi giây, tỉ lệ 5xx, p50/p95/p99 theo `route`, CPU, RAM, đĩa, kết nối Postgres, RAM Redis.
   - **Đợt mở bán:** độ dài hàng chờ, số người được vào mỗi phút, lượt giữ và tỉ lệ `seat_unavailable`, đơn đang chờ tiền, số vé đã bán.
   - **Tiền:** giao dịch theo `outcome`, đơn cần xử lý, thời gian từ lúc tiền về tới lúc có vé.

**Kiểm tra.**
- [x] `test_metrics_use_route_templates`: có `route="/shows/{show_id}/seats"`, không có UUID nào.
- [ ] Chạy bài k6 ở staging: cả ba bảng thay đổi theo.
- [ ] Trong Grafana, số chuỗi số liệu dưới 5.000.

**Đạt khi** bạn trả lời được "hệ thống có ổn không" trong 10 giây khi nhìn bảng đầu tiên.

**Kết quả (18/12/2026).** Bước 1 và 2 xong; file Alloy của bước 3 đã có và đã qua `alloy validate`. Phần còn lại cần tài khoản Grafana Cloud: tạo token, user `monitor` trong Postgres, và ba bảng theo dõi. Test: `test_metrics_use_route_templates`, `test_holds_and_payments_are_counted_by_result`, `test_worker_measures_what_needs_attention`, và thời điểm chạy thành công trong `test_only_a_successful_run_marks_the_worker_alive`. Chi tiết:
- `holds_total` được đếm bằng một dependency có `yield` trên `POST /holds`: nó đọc mã lỗi của endpoint, nên không phải chèn dòng đếm vào trước từng chỗ `raise`.
- `sales_invariant_violations` chạy chính file `ops/load/check.sql` mỗi phút, nên số liệu và bài đo tải luôn dùng cùng một bộ kiểm tra. Dockerfile chép file này vào image; CI có thêm bước nạp code worker trong image, để nếu sau này thiếu file thì CI đỏ, không đợi tới lúc worker chết khi deploy.
- `/metrics` là route khai báo tường minh, không dùng `mount`, vì `mount` sẽ đổi đường dẫn thành `/metrics/`, mà luật nginx ở [C.4](#c4-nginx) chỉ chặn đúng `/metrics`.
- Đã thử ngược: dùng URL thật làm nhãn, quên đếm lượt giữ thành công, quên đếm giao dịch từ webhook, ghi nhận một lần chạy lỗi là thành công. Lần nào test cũng hỏng.

### 5.5 Cảnh báo

🔴 cho bốn dòng đầu, 🟡 cho phần còn lại · 0,5 ngày

**Cách làm.** Gửi về Telegram hoặc ứng dụng Grafana trên điện thoại. Chỉ đặt cảnh báo cho việc **cần bạn làm gì đó ngay**. Mỗi cảnh báo dẫn tới một mục trong [Phụ lục D](#phụ-lục-d-sổ-tay-xử-lý-sự-cố).

| | Cảnh báo | Điều kiện | Làm gì |
| --- | --- | --- | --- |
| 🔴 | API không trả lời | Uptime hỏng 3 lần liên tiếp | [D.1](#d1-api-không-trả-lời) |
| 🔴 | Đối soát ngừng chạy | Cron Monitor lỡ 2 nhịp | [D.2](#d2-worker-ngừng-chạy) |
| 🔴 | Lỗi mới | Sentry: lỗi lần đầu xuất hiện | Đọc báo cáo |
| 🔴 | Dữ liệu bán vé sai | `sales_invariant_violations > 0`, trừ dòng `outbox events given up on` (đã có cảnh báo email tồn đọng). Không cần Grafana: worker ghi `log.error` khi một dòng tăng lên, và Sentry báo như một lỗi mới | [D.5](#d5-dữ-liệu-bán-vé-sai). **Dừng bán** |
| 🟡 | Nhiều lỗi 5xx | Trên 1% trong 5 phút | [D.1](#d1-api-không-trả-lời) |
| 🟡 | Chậm | p95 của `POST /holds` trên 1 giây trong 5 phút | [D.3](#d3-hệ-thống-chậm-trong-lúc-bán) |
| 🟡 | Email tồn đọng | Có vé chưa phát hoặc email chưa gửi quá 1 giờ, trong 10 phút. Worker báo qua Sentry, không cần Grafana | [D.4](#d4-khách-không-nhận-được-email) |
| 🟡 | Webhook của SePay không tới | Ba giao dịch gần nhất trong 24 giờ đều do đối soát tìm thấy, không cái nào do webhook báo (#99), trong 10 phút. Worker báo qua Sentry, không cần Grafana | [D.7](#d7-webhook-sepay-bị-từ-chối) |
| 🟡 | Đơn chờ xử lý | Có đơn hoặc giao dịch chờ admin quá 24 giờ. Worker báo qua Sentry, không cần Grafana | Mở trang admin |
| 🟡 | Sắp hết đĩa | Còn dưới 20% trong 10 phút. Worker báo qua Sentry, không cần Grafana | Dọn image cũ, tăng đĩa. Hết đĩa thì Postgres dừng |
| 🟡 | Redis sắp đầy | Trên 70% `maxmemory` trong 10 phút. Worker báo qua Sentry, không cần Grafana | [D.8](#d8-redis-hỏng-hoặc-đầy) |
| 🟡 | WAL không tới được kho sao lưu | Trong 10 phút. Worker báo qua Sentry, không cần Grafana | Chạy `pgbackrest check`, xem lại token R2. WAL nằm lại trên đĩa của máy chủ cho tới khi đầy |
| 🟡 | Trang web không mở được | Trong 10 phút. Kiểm tra từ ngoài chỉ hỏi API, nên worker hỏi trang chủ qua nginx và báo qua Sentry | [D.11](#d11-trang-web-không-mở-được) |
| 🟡 | Sao lưu cũ | Bản gần nhất quá 26 giờ, hoặc chưa có bản nào. Worker báo qua Sentry, không cần Grafana | Chạy lại lệnh sao lưu ở [4.8](#48-sao-lưu-và-khôi-phục) và đọc lỗi |

**Đã làm ngày 24/12/2026: ba thứ đầy lên hoặc ngừng lại mà không ai thấy** (đĩa, Redis, WAL tới kho sao lưu). `measure()` trong worker đo mỗi phút, từ trong container và bằng quyền sẵn có của app. Đúng mười lần liền thì mới báo, rồi mỗi ngày báo lại một lần cho tới khi hết. Mỗi cảnh báo của worker là một issue riêng trên Sentry, nên cảnh báo cũ chưa đóng không làm mất email của cảnh báo mới.

**Đã làm ngày 25/12/2026: trang web không mở được.** Lượt deploy đầu tiên có trang web chạy bằng `deploy.sh` của bản trước, nên không bật `web_a` và `web_b`: mọi trang trả 503 trong khoảng một phút, API vẫn chạy và không cảnh báo nào kêu. Nay worker hỏi `http://nginx/` mỗi phút.

**Đã làm ngày 25/12/2026: sao lưu cũ.** PostgreSQL giữ file lịch sử của bản sao lưu gần nhất (`*.backup`) trong `pg_wal` cho tới khi có bản sau, nên worker chỉ cần hỏi PostgreSQL giờ của file đó, không cần quyền gì trên máy chủ. Trên staging giờ này khớp `pgbackrest info` tới từng giây. Migration `9a4f0c6d21be` cho role của app gọi `pg_ls_waldir()`: hàm này chỉ liệt kê tên, cỡ và giờ của file, không đọc được nội dung.

**Đã làm ngày 25/12/2026: webhook của SePay không tới.** Diễn tập dòng 5 của [7.4](#74-diễn-tập-sự-cố) cho thấy: khoá webhook sai thì khách vẫn nhận vé nhờ đối soát, chậm nhiều nhất khoảng 6 phút, nhưng không gì báo cho bạn. API chỉ ghi mỗi lần 401 ở mức INFO, còn Sentry chỉ nhận mức ERROR. Nay mỗi phút worker xem ba giao dịch gần nhất trong 24 giờ, và báo khi cả ba đều lấy từ danh sách của SePay.
- Không đếm số lần 401: người lạ gửi webhook giả cũng làm số đó tăng, còn webhook bị Cloudflare chặn hoặc bị tắt trên SePay thì không có lần 401 nào.
- Phân biệt được nhờ `payload` đã lưu: webhook có `transferAmount`, danh sách có `amount_in`. Không cần migration.
- Giới hạn: ngày nào có dưới ba giao dịch thì không báo. Test: `test_messages_of_sepay_that_do_not_arrive_are_noticed`.
- Trên staging cùng ngày: worker khởi động lúc 09:24:46, log báo đúng một lần lúc 09:33:50, và cảnh báo tắt ngay khi có một webhook mới. Email Sentry của nó chưa xem.

**Đã làm ngày 27/12/2026: tiền chờ xử lý và email tồn đọng.** Trước đó hai việc này chỉ là số liệu cho Grafana, mà Grafana chưa có.
- Tiền: có đơn `NEEDS_REVIEW` hoặc `NEEDS_REFUND`, hoặc giao dịch `UNMATCHED`, `DUPLICATE_PAYMENT` hoặc `OVERPAID` chưa đóng, chờ quá 24 giờ.
- Email và vé: tính theo thời gian chờ, không theo số lượng. Điều kiện cũ, hơn 200 email chờ trong 10 phút, sẽ kêu ở mọi đợt bán lớn: Resend nhận 10 email mỗi giây, nên 10.000 đơn cần khoảng 17 phút. Worker bỏ cuộc sau khoảng 4 giờ, nên mọi email bị bỏ đều đã được báo trước đó.
- Mọi cảnh báo loại này nay nhắc lại mỗi ngày cho tới khi hết. Nếu chỉ báo một lần thì một khoản hoàn tiền bị quên sẽ che mọi khoản tới sau.
- Test: `test_money_and_emails_that_wait_too_long_are_noticed`.

**Đã làm ngày 21/12/2026: cảnh báo dữ liệu bán vé sai.**
- `measure()` trong worker chạy `check.sql` mỗi phút. Khi một dòng lớn hơn lần đo trước, nó ghi `check.sql: <số> <vấn đề>. Stop the sale: roadmap D.5`. Vấn đề còn đó thì không ghi lại mỗi phút: 1.440 lần một ngày sẽ dùng hết hạn mức 5.000 lỗi mỗi tháng của Sentry trong vài ngày, và các lỗi khác không tới được nữa. Worker khởi động lại thì ghi lại một lần. Phần đọc Redis chạy sau cùng, nên Redis sập vẫn có cảnh báo này.
- Lúc viết code, tìm ra một báo động giả. Dòng `sold seats without a ticket` lớn hơn 0 trong **mọi** đợt bán: ghế thành `SOLD` cùng lúc với thanh toán, còn vé do worker phát vài giây sau từ sự kiện `OrderPaid`. Cảnh báo `> 0` với lời dặn "dừng bán" sẽ kêu đúng lúc bán đông nhất. Dòng này giờ bỏ qua ghế có sự kiện `OrderPaid` đang chờ xử lý. Ghế vẫn bị đếm nếu sự kiện đã xử lý mà không có vé, như lỗi huỷ show đã sửa ở [3.12](#312-huỷ-show-và-đổi-giờ-diễn), hoặc nếu sự kiện đã bỏ cuộc. Test: `test_seats_waiting_for_their_tickets_raise_no_alarm`. Với `check.sql` cũ, test thấy 2 ghế "sai" ngay sau khi trả tiền.

**Kiểm tra.** Gây từng sự cố 🔴 trên staging và xác nhận điện thoại báo. Ngày 24/12/2026:

| Cảnh báo | Gây ra bằng cách | Lúc | Email tới |
| --- | --- | --- | --- |
| API không trả lời | Dừng `cloudflared` | 10:59:45 | 11:03 |
| Đối soát ngừng chạy | Dừng worker | 12:20:45 | 12:26 |
| Lỗi mới | Một `log.error` thử trong container worker | 12:32:31 | 12:34 |
| Dữ liệu bán vé sai | Đổi một ghế của show thử thành `SOLD` mà không có vé; worker báo lúc 12:57:31, rồi trả ghế lại như cũ | 12:56:58 | 12:59 |

**Đạt khi** mọi cảnh báo 🔴 đã kêu thật ít nhất một lần, và một tuần bình thường có dưới 3 cảnh báo.

### 5.6 Theo dõi việc bán vé

🟡 · 0,5 ngày

**Vì sao.** Organizer sẽ hỏi: bao nhiêu người vào, rơi ở đâu. Dữ liệu đã có sẵn trong Postgres, không cần gắn công cụ theo dõi người dùng nào. Nhờ vậy cũng tránh thu thập dữ liệu hành vi, vốn bị xếp vào loại nhạy cảm.

**Cách làm.**
1. `ops/reports/funnel.sql` và `ops/reports/daily_money.sql` ở [C.9](#c9-báo-cáo).
2. `GET /shows/{id}/funnel` cho organizer và admin, trả các số của câu SQL thứ nhất, cộng số người đã vào hàng chờ (đọc từ Redis).
3. Mỗi sáng trong tuần bán vé: chạy `daily_money.sql`, so cột `received` với sao kê ngân hàng. Lệch một đồng cũng phải tìm ra lý do.

**Kiểm tra.**
- [x] Sau bài k6 1.000 khách: `paid` bằng 1.000, `checkout_to_paid_pct` bằng 100. Ngày 24/12/2026, chạy câu SQL của endpoint với hai show đã đo ở staging: đều đúng.
- [ ] Ở staging, tổng `received` một ngày bằng tổng trong SePay.

**Đạt khi** hai điều trên đúng.

**Kết quả (18/12/2026).** Code và test xong (`test_funnel_counts_each_step_of_a_sale`). Khác kế hoạch:
- Không có `ops/reports/funnel.sql`. Câu SQL chỉ nằm trong endpoint, vì hai bản song song sẽ lệch nhau như các file ở phụ lục đã lệch trước bước 6.1. Admin gọi endpoint được với mọi show.
- Thời gian trung vị trả về bằng giây (`median_choosing_seconds`, `median_paying_seconds`).
- `queue_joined` đếm cả người vào trước giờ mở bán, khi họ chưa có số. Test kiểm tra lúc phát số, mỗi người chỉ được đếm một lần. Số này còn tới khi khoá Redis của hàng chờ hết hạn, một ngày sau giờ diễn.
- `daily_money.sql` giữ nguyên như phụ lục: tám outcome thanh toán hiện có đều nằm ở cột `for_orders` hoặc `to_look_at`. Đã chạy trên DB dev: mỗi ngày, hai cột cộng lại bằng `received`.
- Đã thử ngược: bỏ kiểm tra chủ show, hoặc bỏ một trong hai tập người chờ trong Redis, thì test hỏng.

**24/12/2026:** thêm index `holds (show_id)` và `orders (show_id)`. Trước đó phễu bán vé, huỷ show, đổi giờ show và xoá show nháp đều đọc mọi lượt giữ hoặc mọi đơn của mọi show, nên chậm dần mãi. Đo trên máy dev với 1,3 triệu lượt giữ và 0,9 triệu đơn, một show có 5.000 lượt giữ và 3.000 đơn:

| Việc | Trước | Sau |
| --- | --- | --- |
| Phễu bán vé | 25 ms | 10 ms |
| Huỷ show: chuyển đơn sang chờ hoàn tiền | 126 ms | 40 ms |
| Tìm khách cần báo khi đổi giờ | 19 ms | 4 ms |
| Organizer hỏi show đã có người mua chưa (show chưa bán) | 34 ms | 0,03 ms |
| Xoá show nháp: hai lượt kiểm tra khoá ngoại | 64 ms | 0,06 ms |

Giá phải trả: 16 khách mua liên tục cùng một show, mỗi lượt giữ, đặt và trả tiền tốn 1,74–1,76 ms trước và 1,78–1,86 ms sau. Migration tạo index bằng `CONCURRENTLY` mất 2,5 giây trong lúc vẫn đang bán, lượt mua chậm nhất lúc đó là 9 ms (`test_cancelling_a_show_reads_its_own_orders_and_holds_only`).

### Cổng 5

- [x] Bạn đã tự gây ít nhất ba sự cố ở staging, và cả ba lần đều biết qua cảnh báo chứ không phải do tự mở ra xem. Ngày 24/12/2026: API mất đường ra ngoài, worker ngừng, dữ liệu bán vé sai ([5.5](#55-cảnh-báo)).

---

## Giai đoạn 6: Đo tải và tối ưu

Nguyên tắc: đo, sửa **một** thứ, đo lại. Không tối ưu theo cảm giác.

### 6.1 Kịch bản mở bán bằng k6

🔴 🧪 · 0,5 ngày

**Cách làm.** Các file nằm ở `ops/load/`:

| File | Việc |
| --- | --- |
| `seed.py` | Tạo một show bật hàng chờ và N khách kèm token, in ra JSON. Ghi thẳng vào DB, nên **không bao giờ chạy ở production** |
| `on_sale.js` | Mỗi người dùng ảo là một khách: xem show, vào hàng, poll đúng nhịp, chọn ghế, giữ, tạo đơn, chuyển khoản giả lập có chữ ký thật, chờ tới khi có vé |
| `poll.js` | Chỉ đo số lượt poll mỗi giây tối đa |
| `crowd.js` | Hàng chờ của một đợt bán lớn, tới 100.000 người: vào quanh giờ mở bán (`seed.py --sale-in`), poll đúng nhịp, không mua |
| `check.sql` | Sáu bất biến dữ liệu, dòng nào cũng phải bằng 0 |

Ngưỡng đạt ghi ngay trong kịch bản, lấy từ `requirements.md`: p95 dưới 500 ms, lỗi dưới 1%. Mã 409 `SEAT_UNAVAILABLE` không tính là lỗi, vì đó là hệ thống làm đúng.

**Kiểm tra.** Chạy với 100 khách ở staging.

**Đạt khi** mọi ngưỡng có dấu ✓, `orders_paid` bằng số khách, và `check.sql` toàn số 0.

**Kết quả (18/12/2026).** Bốn file đã nằm ở `ops/load/`. `tests/test_load_seed.py` chạy `seed.py` trong CI, nên model đổi là biết ngay, không phải đợi tới ngày đo. Đã chạy thử trên máy dev với 20 khách, dùng DB và Redis riêng, không gửi mail: mọi ngưỡng ✓, `orders_paid` bằng 20, một lần trùng ghế được thử lại, `check.sql` toàn số 0. `poll.js` ở 300 lượt mỗi giây: 0 lỗi, p95 9 ms. Số đo trên máy dev không dùng làm bằng chứng. Sửa so với bản cũ ở phụ lục:
- `seed.py`: `create_access_token` cần thêm `role`; khách được đặt `email_verified_at`, nếu không hàng chờ trả 403.
- `on_sale.js`: ID giao dịch SePay giả lập ghép từ show và khách. Bản cũ đánh số 1..N, nên ở lần chạy thứ hai trên cùng DB, mọi chuyển khoản đều bị coi là đã ghi và không đơn nào được trả tiền.
- `poll.js`: Host lấy từ biến `HOST`, giống `on_sale.js`.
- `check.sql`: vé mời ([3.15](#315-khoá-ghế-không-bán-và-vé-mời)) nằm trên ghế `INVITED` và không có đơn; đơn thiếu tiền mà admin đã chấp nhận ([3.14](#314-các-luật-nghiệp-vụ-nhỏ)) không bị tính là lỗi. Đã thử từng dòng sửa trên dữ liệu cố tình làm sai, rồi rollback.

**Trên staging (21/12/2026):** chạy thẳng 1.000 khách thay vì 100, ba lần, đều đạt ([6.2](#62-đo-mốc-1000-khách-trên-staging)). Để chạy được 10.000 khách, `on_sale.js` dùng chung một bản token cho mọi người dùng ảo và bỏ nhãn `url`, nếu không k6 tốn hàng GB RAM. Biến `SPREAD` là số giây mà khách tới rải ra, mặc định 5.

### 6.2 Đo mốc 1.000 khách trên staging

🔴 · 1 ngày

**Cần có.** Staging **tạm nâng** lên cùng cấu hình với production. Máy chạy k6 là một VPS khác, cùng vùng.

**Cách làm.**
1. Tắt gửi mail thật: trỏ `SMTP_HOST` về một container Mailpit. Không gửi 1.000 email qua Resend.
2. Đo thẳng vào nginx, không qua Cloudflare. Mở tạm cổng trên địa chỉ mạng riêng bằng một file compose phụ: `nginx: { ports: ["<IP mạng riêng>:80:80"] }`.
3. Trên máy chủ, tạo dữ liệu và chép file sang máy chạy k6:

```bash
docker compose run --rm -T -v "$PWD/ops:/srv/ops:ro" api_a python -m ops.load.seed --customers 1000 --sections 5 > /tmp/seed.json
```

   Trên máy chạy k6:

```bash
docker run --rm -v /tmp/seed.json:/data/seed.json:ro -v "$PWD/ops/load:/scripts:ro" \
  -e BASE=http://<IP mạng riêng>/api/v1 -e HOST=api-staging.<domain> -e VUS=1000 \
  -e ACCOUNT=<BANK_ACCOUNT_NUMBER> -e WEBHOOK_SECRET=<SEPAY_WEBHOOK_SECRET của staging> \
  grafana/k6:2.4.0 run /scripts/on_sale.js
```

4. Trên máy chủ: `docker compose exec -T postgres psql -U eventhub < ops/load/check.sql`.
5. Lặp lại ba lần, lấy lần **tệ nhất**.

**Số tham chiếu** từ bản thử, trên MacBook M4 Pro, hai container API, không giới hạn CPU, đã có các sửa đổi của giai đoạn 1:

| | Kết quả |
| --- | --- |
| Khách | 1.000, tất cả mua được vé |
| Request | 15.990, lỗi 0 |
| p95 | giữ ghế 7,9 ms; tạo đơn 6,6 ms; webhook 6,4 ms; poll 2,7 ms; sơ đồ ghế 2,2 ms |
| Từ lúc tiền về tới lúc có vé | 2 giây |
| Đỉnh CPU | API 31% một nhân; Postgres 12%; Redis 2% |

Trên VPS các số này sẽ cao hơn. Đây **không phải** kết quả để điền vào README.

**Đo lại ngày 19/12/2026** trên máy dev, trọn cụm `compose.prod.yml` (nginx, hai API giới hạn 768 MB, worker, user `eventhub_app`), 1.000 khách, show 5.000 ghế, mỗi lượt một show mới:

| `QUEUE_ADMIT_PER_SECOND` | Mua được vé | Request lỗi | p95 giữ ghế | p95 tạo đơn | Tiền về tới lúc có vé |
| --- | --- | --- | --- | --- | --- |
| 20 (mặc định) | 1.000 | 0 | 16 ms | 15 ms | 2 giây |
| 50 | 1.000 | 0 | 132 ms | 92 ms | 2,2 giây |
| 200 (cố tình quá tải) | 972 tới 1.000 | 0 tới 29 | 0,65 tới 1,97 giây | trên 500 ms | 2,5 giây |

- `check.sql` toàn số 0 ở mọi lượt, kể cả lúc quá tải. Không container nào khởi động lại. RAM đỉnh mỗi API 176 MB, Postgres 409 MB.
- Khi quá tải, nghẽn nằm ở CPU của hai process API, không ở câu SQL (trung bình dưới 0,4 ms). Request lỗi là 503 do chờ kết nối DB quá 3 giây, và chỉ gặp ở lượt đầu sau khi khởi động lại. Vì vậy giữ mặc định 20, và không khởi động lại API ngay trước giờ mở bán.
- Đã sửa: worker phát tối đa 100 đơn rồi nghỉ 2 giây dù còn đơn chờ. Nay một lượt phát tới 1.000 đơn. Ở mức 200, đo xen kẽ ba cặp: vé ra sau 2,5 giây thay vì 8,4, lâu nhất 5 giây thay vì 16. Test: `test_a_burst_of_payments_gets_tickets_in_one_run`.

**Đo lại ngày 21/12/2026**, sau đợt sửa các điểm nghẽn tìm thấy khi đo tải. Cùng máy dev, cùng cụm như trên (nginx, hai API 768 MB, worker, user `eventhub_app`). Code cũ là `dab4cf2`, code mới là `88c5d5b`, hai image build từ hai commit đó và đo xen kẽ trên cùng DB:

| Bài đo | Code cũ | Code mới |
| --- | --- | --- |
| Redis đứng 20 giây giữa lúc 900 khách mua, không bật hàng chờ | 163 lượt giữ ghế và 326 lượt xem trang sự kiện nhận 503, 737/900 khách trả được tiền | 0 lỗi, 900/900 trả được tiền; giữ ghế lâu nhất 1,2 giây, webhook p95 71 ms |
| Postgres đứng 10 giây, 300 lượt poll mỗi giây | Poll p95 6,2 giây, p99 8,1 giây | Poll p95 1,7 ms, p99 2,3 ms; chỉ một lượt mỗi process chờ DB |
| 5.000 người vào hàng chờ đúng giờ mở bán (4.000 vào sớm) | Lượt poll đầu sau giờ mở bán p95 2,2 giây, CPU API 93% | p95 0,73 giây, trung vị 29 ms, CPU API 61% |
| Hai API đứng 60 giây khi 3.000 người đang chờ | 5 giây sau khi API chạy lại cho vào 1.299 người; giữ ghế p95 1,8 giây, 43 lượt giữ ghế và 16 lượt tạo đơn nhận 503 | Cho vào 392 người; giữ ghế p95 172 ms, 0 lỗi |
| 200 lượt xem trang sự kiện đã có trong cache, khách đã đăng nhập | 199 lần đọc bảng `users` | 0 |

- Huỷ show ngay sau khi đơn được trả tiền, worker chưa chạy: code cũ để lại một ghế `SOLD` không có vé, `check.sql` báo mãi; code mới phát vé (hiện là đã huỷ) và `check.sql` không tăng. Đổi `sale_starts_at` khi đang bán: cũ 200, mới 409. Show tạo qua API không gửi `queue_enabled`: cũ tắt, mới bật. Hai giao dịch khác đơn trùng mã ngân hàng và số tiền: cũ im lặng, mới có một dòng log `ERROR`.
- Không đổi, vì không có gì để đổi: 2.000 khách cùng giữ ghế khi **tắt** hàng chờ vẫn như lần kiểm tra trước (222 người bỏ cuộc, 13% lượt giữ ghế và 6,5% webhook nhận 503, do CPU hai API chạm 100%). Cũng 2.000 khách đó khi **bật** hàng chờ, nay là mặc định: 2.000 người có vé, 0 request lỗi, p95 giữ ghế 8,8 ms. 1.000 khách mua trọn luồng: 1.000 người có vé, 0 lỗi, p95 giữ ghế 8,5 ms, tiền về tới lúc có vé 2 giây.
- `check.sql` bằng 0 sau mọi bài, trừ đúng ghế do bài huỷ show trên code cũ để lại. Không container nào khởi động lại. Kịch bản và lệnh chạy nằm ngoài repo; số trên máy dev không dùng làm bằng chứng cho README.

**Đo trên staging, tối 21/12/2026**, commit `46bb408`. Máy là i5-13400F, 32 GB RAM. Hai cấu hình: mọi container EventHub bị khoá vào 4 luồng CPU (0–3), gần với VPS production; và cả máy, 16 luồng. k6 chạy trên cùng máy: ở cấu hình đầu nó dùng riêng các luồng 4–11, ở cấu hình sau nó tranh CPU với hệ thống. Email đi vào Mailpit, Sentry tắt.

| Bài | 4 luồng CPU | Cả máy |
| --- | --- | --- |
| **1.000 khách** mua, tới trong 5 giây | Ba lần đều 1.000 người có vé, 0 lỗi. Lần tệ nhất, p95: giữ ghế 29,5 ms, tạo đơn 21,7 ms, webhook 28,1 ms, poll 8,6 ms, sơ đồ ghế 17,1 ms | 1.000 người có vé, 0 lỗi, p95 giữ ghế 33 ms |
| Trần của `poll.js` | Khoảng 1.700 lượt mỗi giây | Khoảng 1.860 lượt mỗi giây |
| **10.000 khách** mua, tới trong 5 giây | **Không đạt:** 710 người có vé, 45% request lỗi | **Không đạt:** 1.447 người có vé, 38% lỗi |
| 10.000 khách mua, tới rải trong 60 giây | **Không đạt:** 7.729 người có vé, 1,04% lỗi, p95 giữ ghế 1,4 giây | **Không đạt:** 8.706 người có vé, 0,5% lỗi, p95 giữ ghế 695 ms |
| 10.000 người chỉ chờ, 80% vào trước giờ mở bán | 0 lỗi, nhưng p95 poll 2,6 giây trong 30 giây đầu sau giờ mở bán | 0 lỗi, p95 poll lúc đó 2,0 giây |
| **100.000 người** chờ, thêm 2.000 người mua show khác | **Không đạt:** 49,5% request lỗi, 64 trên 2.000 người mua có vé | **Không đạt:** 60% lỗi, 9 trên 2.000 (k6 cũng chiếm gần hết CPU) |

- **Dữ liệu luôn đúng.** `check.sql` toàn số 0 và không container nào khởi động lại hay hết RAM ở mọi lượt, kể cả lúc quá tải nặng nhất.
- Số người có vé ở các bài không đạt là mức tối thiểu: k6 bỏ cuộc ngay ở lỗi đầu tiên, còn khách thật sẽ thử lại. Đo thẳng vào nginx nên cũng không có cache của Cloudflare ([4.5](#45-cache-dữ-liệu-công-khai-ở-cdn)), vốn đỡ được trang show, trang sự kiện và sơ đồ ghế.

**Chỗ nghẽn khi vượt 1.000 khách,** theo mức ảnh hưởng:
1. **Hai process API.** Mỗi process Python chỉ dùng được khoảng một nhân, nên gấp 4 lần số CPU mà trần poll chỉ tăng 9%.
2. **nginx biến "chậm" thành "sập".** Cú dồn làm đầy hàng đợi kết nối của uvicorn. nginx chờ kết nối quá 2 giây, và với `max_fails=1` thì một lần như vậy là đủ để coi API đó đã chết. Cả hai API "chết" thì mọi request nhận 503 ngay lập tức, dù API vẫn đang chạy: 338.000 dòng `no live upstreams` ở bài 100.000 người.
3. **`Retry-After: 2`.** Người đang chờ poll mỗi 10 giây, nhưng 503 bảo họ quay lại sau 2 giây, đúng lúc đang quá tải.
4. **Giây mở bán.** Mọi người vào sớm được hẹn poll lại trong cùng 3 giây: 8.000 người là 2.700 lượt mỗi giây, vượt trần.
5. **Pool kết nối DB** cạn khi API quá tải: 503 sau 3 giây chờ, kể cả với webhook SePay (đối soát sẽ bù lại).
6. **Worker** chạm 100% CPU ở khoảng 18 đơn mỗi giây. Vé ra chậm nhất 20 giây sau khi tiền về.
7. **Sơ đồ ghế** 25.000 ghế nặng 3,4 MB mỗi lần tải: 10.000 khách kéo về 28 GB. Cần cache ở CDN và `/seats/status` ([6.4](#64-tách-trạng-thái-ghế-khỏi-sơ-đồ-ghế)).
8. **Log** trên máy chỉ giữ được vài phút lúc cao điểm. Phải đẩy ra ngoài máy trước đợt bán lớn ([5.4](#54-số-liệu-và-bảng-theo-dõi)).

Phần đã đủ nhanh: Redis xếp số cho 80.000 người vào sớm trong 102 ms. RAM mỗi API cao nhất 257 MB trên 768 MB.

**Đã sửa chỗ nghẽn 1, 2 và 3 (23/12/2026):**
- Bốn bản API thay vì hai. Dùng thêm container thay vì `uvicorn --workers`, vì mỗi process giữ số liệu Prometheus riêng, và `/metrics` khi đó chỉ trả số của một process ngẫu nhiên.
- nginx có danh sách `backup` ([4.3](#43-nginx)).
- 503 do nginx trả kèm `Retry-After` 6 tới 14 giây, ngẫu nhiên, thay vì 2.

Đo trên máy dev (M4 Pro), mọi container EventHub khoá vào 4 luồng CPU, k6 dùng 7 luồng khác. Hai cấu hình cùng một image, chỉ khác số bản API và `nginx.conf`:

| Bài | Hai API, nginx cũ | Bốn API, nginx mới |
| --- | --- | --- |
| 10.000 khách mua, tới trong 5 giây; đo 30 giây đầu | 37,8% request lỗi, 33% vào được hàng, 63 đơn có vé, 14.421 dòng `no live upstreams` | 1,7% request lỗi, 91% vào được hàng, 368 đơn có vé, 0 dòng |
| Trần của `poll.js` | Khoảng 3.000 lượt mỗi giây (đo với hai API và nginx mới) | Khoảng 4.790 lượt mỗi giây |

- 1.000 khách mua trọn luồng với cấu hình mới: 1.000 người có vé, 0 lỗi, p95 giữ ghế 8,6 ms.
- Phần lỗi còn lại lúc đó không do nginx nữa, mà do API trả 503 vì chờ kết nối DB quá 3 giây, phần lớn ở lượt vào hàng (chỗ nghẽn 5).

**Đã sửa lượt vào hàng, phần lớn của chỗ nghẽn 5 (23/12/2026):**
- Nguyên nhân không phải PostgreSQL chậm. Trong cú dồn, trung bình 37 trên 60 kết nối của API ở trạng thái `idle in transaction`, chưa tới 2 kết nối đang chạy câu SQL. Mỗi lượt vào hàng giữ một kết nối qua nhiều lượt hỏi và đáp, và sau mỗi lần PostgreSQL trả lời lại phải chờ Python xử lý hàng nghìn request khác. 15 kết nối của mỗi process bị giữ hết, người đến sau chờ quá 3 giây và nhận 503.
- Vì vậy không tăng pool: thêm kết nối chỉ thêm số kết nối ngồi chờ Python.
- Nay các lượt vào hàng tới cùng lúc trong một process dùng chung một lượt đọc user và show, trên **một** kết nối (`_read_waiting` trong `app/queue/router.py`). Lượt đọc luôn bắt đầu sau khi request tới, nên đăng xuất, đổi vai trò hay huỷ show vẫn có hiệu lực ngay. Khi PostgreSQL bận thật, mọi người đang chờ nhận 503 cùng lúc.
- Test: `test_a_crowd_joining_at_once_takes_one_database_connection`, `test_joins_read_together_each_get_their_own_answer`, `test_joins_fail_together_when_postgresql_is_busy_then_work_again`.

Cùng cách đo và cùng bốn API như trên, 10.000 khách tới trong 5 giây, 30 giây đầu, mỗi bản hai lượt:

| | Trước | Sau |
| --- | --- | --- |
| Lượt vào hàng bị 503 | 939 và 717 trên 10.000 | 0 và 0 |
| Request lỗi | 1,75% và 1,26% | 0% và 0% |
| Thời gian vào hàng, trung vị | 0,11 giây cả hai lượt | 0,40 và 0,43 giây |
| Thời gian vào hàng, p95 | 5,9 và 5,3 giây | 3,2 và 5,3 giây |

- Khách không còn bị từ chối, nhưng **vẫn phải chờ vài giây** lúc dồn: CPU của bốn API đã đầy.
- 1.000 khách mua trọn luồng: 1.000 người có vé, 0 lỗi. `check.sql` toàn số 0 ở mọi lượt.
- `GET /shows` và `GET /events/{id}` lúc đó chưa dùng chung một lượt đọc khi cache 2 giây hết hạn. Trên staging nó gây lỗi thật (xem dưới), và đã sửa ngay sau đó.

**Đo lại trên staging, tối 23/12/2026**, commit `bee0275` (bốn API, nginx mới, lượt vào hàng mới; chưa có bản sửa `GET /shows`). Cùng máy và cùng cách đo như ngày 21/12, mỗi bài một lượt. Bốn luồng CPU là 2 nhân thật, tám luồng là 4 nhân thật; k6 dùng tám luồng khác.

| Bài | 21/12, 4 luồng, hai API | 4 luồng, bốn API | 8 luồng, bốn API |
| --- | --- | --- | --- |
| 1.000 khách mua | 1.000 người có vé, 0 lỗi | 1.000 người, 0 lỗi, p95 giữ ghế 26 ms | |
| 10.000 khách mua, tới trong 5 giây | 710 người, 45% lỗi | 9.084 người, 0,40% lỗi, p95 giữ ghế 2,2 giây | **Đạt:** 10.000 người, 0 lỗi, p95 giữ ghế 228 ms, poll 156 ms |
| 10.000 khách mua, tới rải trong 60 giây | 7.729 người, 1,04% lỗi | 9.567 người, 0,15% lỗi, p95 giữ ghế 2,6 giây | |
| 10.000 người chỉ chờ | 0 lỗi, p95 poll 2,6 giây trong 30 giây đầu | 0 lỗi, p95 poll lúc đó 1,4 giây | |
| 100.000 người chờ, thêm 2.000 người mua show khác | 49,5% lỗi, 64 người mua có vé | 15,9% lỗi, 82% vào được hàng, 1.238 người có vé | 13,3% lỗi, 86% vào được hàng, 1.960 người có vé |
| Trần của `poll.js` | Khoảng 1.700 lượt mỗi giây | | Khoảng 2.500 lượt mỗi giây |

- `check.sql` toàn số 0, không container nào khởi động lại hay hết RAM ở mọi lượt. RAM mỗi API cao nhất 230 MB trên 768 MB, nên thêm RAM không giúp gì.
- **10.000 khách cùng lúc cần 4 nhân thật** (thường là 8 vCPU loại dành riêng). Bốn bản API, PostgreSQL và worker đều dùng trọn một luồng lúc cao điểm.
- **Danh sách show** đếm lại 198.000 ghế của 22 show, có câu mất 1,2 giây, và chiếm hết kết nối DB: 470 lượt vào hàng nhận 503 trong một giây. Đã sửa (`9033f1b`); trên máy dev với 2 CPU, lỗi giảm từ 0,82% xuống 0,01%. Chưa đo trên staging.
- **`uvloop` chỉ nhận một kết nối mới mỗi vòng lặp.** Khi API bận, kết nối nằm chờ trong kernel: 876 request chờ đủ 30 giây mà Python chưa thấy. Vẫn giữ `uvloop`: đổi sang vòng lặp chuẩn thì hết treo, nhưng lỗi trên 2 CPU tăng từ 0,05% lên 3,43%, và từ 0,01% lên 2,34% khi đã sửa `GET /shows`.
- **100.000 người** là bài toán của lượt poll. `poll_after_ms` tối đa 10 giây, nên họ tạo 10.000 lượt mỗi giây, gấp bốn lần trần. Bốn API chạy hết CPU từ khi mới có khoảng 25.000 người vào. Sau đó k6 cũng dùng hết tám luồng của nó, nên số giây chờ ở bài này không chính xác; muốn đo đúng phải có máy riêng cho k6.
- Còn lại: chỗ nghẽn 6, 7 và 8.

**Đo lại trên staging, đêm 24/12/2026**, commit `305b7a4` (đủ các bản sửa), bốn API trên 8 luồng (4 nhân thật):
- **10.000 khách tới trong 5 giây: đạt cả ba lượt.** Mỗi lượt 10.000 người có vé, 0 lỗi trên khoảng 203.000 request. Lượt tệ nhất: p95 giữ ghế 122 ms, tạo đơn 66 ms, webhook 73 ms, poll 154 ms, sơ đồ ghế 166 ms.
- **Cùng bài đó trên 4 luồng (2 nhân thật): đạt, nhưng sát ngưỡng** (một lượt). 10.000 người có vé, 0 lỗi, p95 giữ ghế 407 ms, poll 496 ms; trước các bản sửa là 9.084 người và 2,2 giây. Vài khách vẫn chờ tới 20 giây.
- **100.000 người chờ, thêm 2.000 người mua show khác: chưa đạt** (một lượt). Lỗi 0,69% (trước là 13,3%), 98,4% vào được hàng (trước là 86%), p95 poll trước giờ mở bán 4 ms, trong 30 giây đầu 4 giây. Nhóm mua: 1.616 người có vé, 1,36% lỗi, p95 giữ ghế 1,9 giây. Lần này k6 còn dư CPU.
- Trong phút mở bán của bài đó, bốn API dùng hết CPU và ngắt 13.980 kết nối. Nguyên nhân: mỗi process chỉ được mở 1.024 file. Hết số đó thì uvicorn đóng mọi kết nối đang chờ, tới khoảng 2.000 cái một lần, và không ghi log. Đã thử lại trong một container riêng với 3.000 kết nối cùng lúc: giới hạn 1.024 thì 1.990 kết nối bị đóng, giới hạn 8.192 thì không kết nối nào.
- `check.sql` toàn số 0, không container nào khởi động lại ở cả năm lượt.

**Đã sửa nhịp poll, chỗ nghẽn 4 (24/12/2026):**
- Người ở xa poll mỗi 60 giây thay vì 10 giây. Người gần tới lượt vẫn poll thường xuyên như cũ, vì nhịp là một nửa thời gian còn phải chờ. Đổi lại, người ở xa thấy vị trí của mình cập nhật chậm hơn.
- Người vào trước giờ mở bán poll lần lượt theo thứ tự lúc vào, 1.500 người mỗi giây, thay vì tất cả trong cùng 3 giây. Số thứ tự vẫn rút ngẫu nhiên. Người cuối trong 10.000 người biết vị trí sau 7 giây.
- Bản đầu giãn theo số người **đang** chờ lúc poll. Đo thì thấy chưa đủ: ai vào khi hàng còn ngắn chỉ được giãn 3 giây, nên giây cao điểm vẫn là 5.628 request.
- Thứ tự đó nằm ở khoá Redis mới, `queue:{show}:early`. Lúc deploy bản này, ai đang chờ một show **chưa** mở bán phải vào hàng lại.

Đo trên máy dev, 40.000 người chờ (33.000 vào trong 50 giây trước giờ mở bán, 7.000 trong 10 giây sau), bốn API trên 4 CPU, mỗi bản một lượt:

| | Trước | Sau |
| --- | --- | --- |
| Request lỗi | 0,95% | 0% |
| Không vào được hàng | 254 người | 0 |
| p95 poll trong 30 giây đầu | 5,97 giây | 5 ms |
| Tổng số request | 437.533 | 142.477 |
| Giây cao điểm | 7.328 request | 2.938 request |

**50.000 người chờ trên staging: đạt, trừ một mốc** (sáng 24/12/2026, commit `851ec43`, bốn API trên 8 luồng, hai lượt). Cách đo giống bài 100.000 người, gồm cả 2.000 người mua show khác, chỉ bớt một nửa số người chờ:

| | Mốc | 100.000 người, đêm 24/12 | 50.000 người, lượt 1 | 50.000 người, lượt 2 |
| --- | --- | --- | --- | --- |
| Request lỗi: người chờ, người mua | Dưới 1% | 0,69% và 1,36% | 0 và 0 | 0 và 0 |
| Vào được hàng | | 98,4% | 100% | 100% |
| Người mua có vé | 2.000 | 1.616 | 2.000 | 2.000 |
| p95 giữ ghế | 500 ms | 1.940 ms | 403 ms | 296 ms |
| p95 poll của người mua | 500 ms | 3.280 ms | 426 ms | 422 ms |
| p95 vào hàng | 500 ms | 742 ms | 109 ms | 87 ms |
| p95 poll của người chờ, 30 giây đầu | 200 ms | 3.990 ms | **477 ms** | **490 ms** |
| p95 poll của người chờ, sau đó | 200 ms | 1.140 ms | 55 ms | 44 ms |

- Mốc chưa đạt là của người đang chờ, không phải người đang mua: trong 30 giây đầu họ biết số của mình sau khoảng nửa giây, lâu nhất 2,2 giây. Bốn API dùng hết CPU khoảng 26 giây sau giờ mở bán (bài 100.000 người: khoảng 70 giây), vì 2.000 người mua vào cùng lúc trong 5 giây.
- Lượt 1 giữ giới hạn 1.024 file mở, lượt 2 nâng tạm lên 8.192 trong tiến trình đang chạy. Kết quả như nhau, vì một API chỉ mở nhiều nhất 645 file. Giới hạn này chỉ chạm tới khi đông hơn, hoặc khi API chậm hơn máy này. Vì vậy `compose.prod.yml` đặt 8.192 cho mỗi bản API (`ulimits`); worker không cần. Test: `test_a_copy_of_the_api_may_open_more_files_than_docker_allows_by_default`.
- `check.sql` toàn số 0, không container nào khởi động lại ở cả hai lượt.

**Kiểm tra.**
- [x] Mọi ngưỡng đạt ở cả ba lần.
- [x] `check.sql` toàn số 0 ở cả ba lần.
- [x] Không container nào khởi động lại.
- [x] Bảng Evidence trong README có số đo, ngày đo, commit, cấu hình máy.

**Đạt khi** bốn mục trên đúng. Nếu không đạt: làm 6.3, rồi đo lại. Khi có VPS production thì chạy lại bài 1.000 khách trên đó: nhân của VPS thường chậm hơn máy này.

### 6.3 Poll hàng chờ không đọc Postgres

🟡 🧪 · 0,5 ngày

**Vì sao (S1).** Mỗi lượt poll đọc Postgres hai lần: lấy user và lấy show. Đây là luồng duy nhất có tải tăng theo số người **chờ**. Số đo với hai process API, tải tăng dần tới 6.000 lượt mỗi giây trong 40 giây:

| | Trước | Sau |
| --- | --- | --- |
| p95 | 2,28 **giây** | 2,28 **mili giây** |
| Request lỗi | 3,26% | 0% |
| Giao dịch Postgres | 141.072 | 1.321 |
| Số lượt phục vụ được | 74.179 | 153.497 |

Sau khi sửa, giới hạn là CPU của app, khoảng 3.000 lượt poll mỗi giây cho mỗi process trên máy thử.

**Cách làm.**
1. `app/auth/security.py`: thêm `token_user_id`, chỉ kiểm tra chữ ký của token, không đọc DB.
2. `app/queue/router.py`: `queue_status` dùng `token_user_id`. Thông tin show (`starts_at`, `sale_starts_at`) giữ trong bộ nhớ của process, làm mới sau `CACHE_TTL_SECONDS`, có khoá để chỉ một request đi đọc DB.
3. Chấp nhận: người vừa bị đăng xuất vẫn poll được tới khi token hết hạn. Họ bị chặn ở `POST /holds`.

**Kiểm tra.**
- [x] `test_polling_does_not_read_postgresql`: đếm câu SQL trong 5 lượt poll, mong đợi danh sách rỗng.
- [x] `poll.js` trước và sau, cùng một cấu hình: gấp 2,4 lần (25/12/2026, bên dưới). Đo trên máy dev, vì đo bản trước khi sửa trên staging thì phải thay code đang chạy ở đó.

**Đạt khi** test đạt, và số lượt poll mỗi giây tăng ít nhất gấp đôi trên staging.

**Kết quả (18/12/2026).** Code và test xong. Thêm so với kế hoạch:
- Test bắn thêm 20 lượt poll cùng lúc khi chưa có gì trong bộ nhớ, và đòi đúng 1 câu SQL. Đã thử ngược: bỏ khoá, hoặc bỏ bước kiểm tra lại bên trong khoá, thì có 20 câu và test hỏng.
- Show đã huỷ hay bị gỡ vẫn được poll thêm tối đa `CACHE_TTL_SECONDS` (2 giây), vì `POST /holds` đọc Postgres và từ chối nó.
- Lượt poll không còn kiểm tra vai trò: queue token chỉ được cấp cho khách đã xác minh email, và token đó ghi tên họ.
- Chạy thử trên máy dev, một process, `poll.js` ở 3.000 lượt mỗi giây: trước là 961 lượt mỗi giây, p95 2,02 giây, 0,81% lỗi; sau là 1.740 lượt mỗi giây, p95 369 ms, 0 lỗi. Gấp 1,8 lần, vì giờ giới hạn là CPU của process, và k6 chạy trong Docker trên cùng máy. Số trên máy dev không dùng làm bằng chứng.

**25/12/2026, đo lại bản trước và sau trên máy dev.** Cùng image và thư viện, chỉ khác thư mục `app/`; một process API được riêng một CPU, k6 ở các CPU khác; `poll.js` ở 5.000 lượt mỗi giây, mỗi bản hai lượt, số dưới là trung bình:

| | Trước (`4cae3f4`) | Sau (`73ab9ef`) | Bản ngày 24/12 (`9d66749`) |
| --- | --- | --- | --- |
| Số lượt trả lời mỗi giây | 872 | 2.072 | 1.822 |
| Request lỗi | 8,7% | 0% | 0% |
| p95 | 3 giây | 0,47 giây | 0,52 giây |
| CPU của API cho một lượt | 1,14 ms | 0,48 ms | 0,55 ms |
| Giao dịch Postgres cho một lượt | 2 | 0 | 0 |

**21/12/2026:** hai chỗ dồn tải của hàng chờ, tìm thấy khi đo tải:
- Sau 2 phút không ai poll được (API sập), lượt poll kế tiếp cho vào cùng lúc mọi người đáng lẽ đã được vào: 2.400 người ở mức 20 mỗi giây. Nay `advance()` chỉ cộng tối đa 15 giây. Người gần tới lượt poll thường xuyên hơn thế, nên lúc bình thường không chậm đi (`test_after_an_outage_at_most_15_seconds_of_customers_come_in_at_once`).
- Người vào hàng trước giờ mở bán đều được hẹn poll lại đúng giây mở bán. Lúc đó hẹn thêm 0 tới 3 giây ngẫu nhiên; từ 23/12/2026 họ poll lần lượt, 1.500 người mỗi giây (`test_early_joiners_poll_one_after_another_once_the_sale_opens`). Số của họ được rút cùng một lúc, nên poll muộn vài giây không mất chỗ.

Cùng ngày: DB bận thì lượt poll dùng tạm thông tin show đã có (`test_polls_go_on_with_the_old_copy_of_the_show_while_postgresql_is_busy`). Trước đó, khi bản trong RAM hết hạn, mọi lượt poll của process xếp hàng chờ một lượt đọc DB. Lượt đó lỗi thì không lưu gì, nên từng lượt sau lần lượt đọc lại và đều nhận 503. Nay một lượt đọc, các lượt khác trả ngay từ bản cũ. Đọc lỗi thì giữ bản cũ thêm `CACHE_TTL_SECONDS`. Chỉ khi chưa từng có bản nào thì mới trả lỗi.

Cùng ngày: không đổi được `sale_starts_at` khi show đã mở bán (sự kiện `PUBLISHED`, giờ mở bán đã qua hoặc để trống), mã `409 INVALID_STATE` (`test_sale_must_start_before_the_show`). Trước đó, dời giờ mở bán khi hàng chờ đã mở thì hàng chờ vẫn cho khách vào, nhưng `POST /holds` từ chối vì chưa tới giờ, và khách mất dần 10 phút được vào mà không giữ được ghế. Muốn ngừng bán giữa chừng thì cần một tính năng riêng, chưa làm.

Cùng ngày: show mới bật hàng chờ mặc định (`test_a_new_show_has_a_waiting_room_unless_its_organizer_turns_it_off`). Lý do: khi đo 2.000 khách cùng giữ ghế mà không bật hàng chờ, 221 người bỏ cuộc, 13% lượt giữ ghế và 7% webhook thanh toán nhận 503; organizer chỉ cần quên bật là gặp đúng cảnh đó. Show nhỏ vẫn chạy được với hàng chờ: ở mức 20 người mỗi giây, khách vào gần như ngay. Organizer vẫn tắt được. Chỉ đổi mặc định trong API, không đổi mặc định của cột, nên không cần migration.

### 6.4 Tách trạng thái ghế khỏi sơ đồ ghế

🟡 · 1 ngày

**Vì sao.** Trong lúc chọn ghế, khách làm mới liên tục. Phần thay đổi chỉ là trạng thái, nhưng mỗi lần phải tải lại cả sơ đồ:

| Show | Sơ đồ đầy đủ | Nén gzip | Chỉ trạng thái |
| --- | --- | --- | --- |
| 5.000 ghế | 0,67 MB | 141 KB | 5 KB |
| 20.000 ghế | 2,68 MB | 565 KB | 20 KB |

**Cách làm.**
1. Thêm `GET /shows/{id}/seats/status`, trả `{"as_of": "...", "status": "AAHSA..."}`. Mỗi ký tự là một ghế, đúng thứ tự của `/seats`: `A` trống, `H` đang giữ, `S` đã bán, `B` khoá.
2. Câu query chỉ đọc `show_seats`, sắp theo `seat_id`. Dùng lại `cached(...)`, `max-age=2`.
3. `/seats` giữ nguyên để không phá frontend. Khi frontend đã chuyển, tăng `max-age` của nó lên 60 giây.

**Kiểm tra.**
- [x] Test: giữ một ghế, ký tự ở đúng vị trí của ghế đó đổi từ `A` sang `H`; độ dài chuỗi bằng số ghế trong `/seats`.
- [x] Show 20.000 ghế: phản hồi dưới 25 KB.

**Đạt khi** test đạt, và frontend chỉ tải sơ đồ đầy đủ một lần.

**Kết quả (24/12/2026).** Trang chọn ghế tải sơ đồ một lần, rồi hỏi `/seats/status` mỗi 3 giây (`web/src/pages/Buy.tsx`).

**Kết quả (18/12/2026).** Backend xong (`test_seat_status_is_one_letter_per_seat_in_seat_map_order`). Show 20.000 ghế đo trên máy dev: `/seats/status` 20.056 byte, 11 ms; `/seats` 2,75 MB, 142 ms. Khác kế hoạch:
- Mỗi ký tự là chữ cái đầu của trạng thái trong `/seats`, nên có thêm `I` cho vé mời ([3.15](#315-khoá-ghế-không-bán-và-vé-mời)). `/seats` vốn đã công khai trạng thái này.
- Cả chuỗi được ghép ngay trong Postgres (`string_agg` theo `seat_id`), nên chỉ trả về một dòng. Thứ tự đúng với `/seats` vì venue tạo mọi ghế trong một lệnh INSERT, theo thứ tự khai báo.
- `max-age` lấy theo `CACHE_TTL_SECONDS` (mặc định 2), để khi tắt cache thì trình duyệt cũng không giữ.
- Đã thử ngược: đảo thứ tự ghế, bỏ điều kiện show đã công bố, hoặc bỏ `Cache-Control`, thì test hỏng.
- Bước 3 xong: `max-age` của `/seats` là 60 giây, vì trang mua vé chỉ tải nó một lần rồi hỏi `/seats/status`. Bản trong Redis vẫn sống 2 giây. Đổi giá vé thì sơ đồ có thể hiện giá cũ thêm khoảng một phút; lúc giữ ghế, khách thấy giá đúng.

### 6.5 Các điểm chưa tối ưu còn lại

⚪ Chỉ làm khi số đo chỉ ra.

**Cách làm.** Mỗi mục là một thay đổi riêng, theo cột cuối.

| Điểm | Ở đâu | Khi nào làm, làm gì |
| --- | --- | --- |
| Mỗi email mở một kết nối SMTP mới | `app/mailer.py` | Khi `outbox_pending` không giảm kịp. Giữ kết nối và gửi nhiều email |
| ~~Worker giữ transaction trong lúc gửi mail~~ | `process_outbox` | **Đã làm 24/12/2026.** Lùi `next_attempt_at` 5 phút, commit, gửi, rồi đánh dấu xong. Worker chết giữa lúc gửi thì email được gửi lại sau 5 phút, cùng mã chống trùng (`test_no_email_is_sent_inside_a_transaction`, `test_an_email_whose_worker_died_while_sending_is_sent_again`) |
| `GET /venues` đếm lại toàn bộ ghế mỗi lần gọi, không phân trang | `venues_out` | Khi có hơn khoảng 20 venue lớn. Lưu sẵn số ghế theo khu |
| ~~`GET /shows` với tham số `from` tuỳ ý luôn bỏ qua cache~~ | `list_shows` | **Đã làm 23/12/2026.** Làm tròn `from` và `to` tới phút, và đếm ghế trống riêng, mỗi show một lần mỗi 2 giây ở mỗi process. Số đo ở [4.3](#43-nginx) (`test_a_list_page_no_cache_has_does_not_count_the_seats_again`) |
| `open()` trong Lua trộn mọi người chờ sớm trong một lệnh, chặn Redis | `app/queue/router.py` | Đo với 100.000 người trước đợt bán lớn. Trên 200 ms thì chia nhỏ |
| ~~`outbox` không bao giờ được dọn~~ | `delete_old_rows` trong `app/worker.py` | **Đã làm 24/12/2026.** Mỗi ngày worker xoá sự kiện đã xử lý quá 90 ngày; sự kiện đang chờ hoặc đã bỏ cuộc thì giữ lại. Trước đó mỗi triệu sự kiện thêm khoảng 235 MB, mãi mãi. Đo với 1,3 triệu sự kiện: xoá 300.000 dòng cũ mất 0,3 giây, lượt không có gì để xoá 0,1 giây (`test_events_are_deleted_90_days_after_they_were_processed`) |
| ~~`password_reset_tokens` không bao giờ được dọn~~ | `delete_old_rows` trong `app/worker.py` | **Đã làm 24/12/2026.** Xoá link đã hết hạn quá 90 ngày, cùng lượt với `outbox` (`test_password_reset_links_are_deleted_90_days_after_they_expired`) |
| ~~Đoạn phân trang lặp ở 9 nơi; câu đếm giới hạn 8 vé lặp ở 2 nơi~~ | `app/schemas.py`, `app/booking/router.py` | **Đã làm 24/12/2026.** Gom thành `paginate()` và `tickets_taken()`, bớt 60 dòng |
| `check.sql` đọc toàn bộ vé, ghế, đơn và lượt giữ mỗi phút | `measure` trong `app/worker.py` | Đo trên máy dev: 0,7 giây với 500.000 vé, 3,3 giây với 2 triệu. Khi quá 5 giây thì chỉ kiểm tra show chưa diễn: chạm `statement_timeout` 10 giây là số liệu cảnh báo ngừng cập nhật |
| ~~Thống kê soát vé và doanh thu đọc vé của mọi show~~ | `check_in_summary`, `show_revenue` | **Đã làm 20/12/2026.** Với 2 triệu vé, show 5.000 vé: soát vé 94 → 5 ms, doanh thu 155 → 7 ms (`test_reports_read_the_tickets_and_orders_of_their_show_only`) |
| ~~Trang sự kiện đọc user từ DB trước cả khi đọc cache~~ | `get_event` | **Đã làm 21/12/2026.** Mỗi lượt xem của khách đã đăng nhập tốn một câu SQL và giữ một kết nối DB trong lúc đọc Redis. Nay chỉ đọc user khi sự kiện chưa xuất bản, như sơ đồ ghế (`test_a_cached_event_page_costs_signed_in_customers_no_query`) |
| ~~Danh sách show và trang sự kiện: mỗi người mở lúc cache hết hạn tự đọc DB~~ | `list_shows`, `get_event` | **Đã làm 23/12/2026.** Nay họ dùng chung một lượt đọc ở mỗi process, như sơ đồ ghế. 400 người mở liên tục một trang sự kiện trong 5 giây, bốn API trên máy dev: số lần đọc sự kiện 405 và 557 → 13 và 13, số kết nối DB bận cùng lúc 53 → 4, trang chậm nhất 277 → 140 ms (`test_simultaneous_event_pages_share_the_work`) |

**Kiểm tra.** Với mục nào đã làm: chạy lại đúng phép đo đã khiến bạn chọn nó, và `check.sql`.

**Đạt khi** có số đo trước và sau trong commit. Số không tốt lên rõ rệt thì bỏ thay đổi đó.

### Cổng 6

- [x] Bảng Evidence trong README đã đủ bốn dòng, mỗi dòng có link tới test hoặc kịch bản.

---

## Giai đoạn 7: Ra mắt

### 7.1 Kiểm chứng SePay bằng tiền thật

🔴 · 0,5 ngày · trên production, trước khi mở cho khách

**Vì sao.** Toàn bộ phần chống tính tiền hai lần ([1.1](#11-một-lần-chuyển-tiền-chỉ-được-tính-một-lần)) dựa trên một giả định mà tài liệu SePay không nói thẳng: mã tham chiếu của ngân hàng trong webhook giống trong API. [Hướng dẫn đối soát](https://developer.sepay.vn/vi/sepay-webhooks/doi-soat-giao-dich) của họ so `reference_number` của API với đúng cột mà [mẫu code webhook](https://docs.sepay.vn/lap-trinh-webhooks.html) ghi từ `referenceCode`, tức là SePay cũng coi hai mã là một (đọc ngày 24/12/2026). Nhưng chỉ tiền thật mới xác nhận được.

**Cần có.** SePay ở chế độ Live, tài khoản ngân hàng thật, hai tài khoản ngân hàng khác nhau để chuyển đi (nội dung chuyển khoản bị mỗi ngân hàng sửa một kiểu). Một sự kiện thử không công khai rộng rãi, giá vé 2.000đ.

**Cách làm và kiểm tra.** Chạy lần lượt, mỗi dòng là một đơn mới:

| # | Làm gì | Phải thấy |
| --- | --- | --- |
| 1 | Quét QR, chuyển đúng số tiền | `PAID`, có vé trong 10 giây, email tới. Tên người nhận trong app ngân hàng là tên của bạn |
| 2 | Chuyển 1.000đ, rồi bù 1.000đ | `PENDING` còn thiếu 1.000đ, rồi `PAID` |
| 3 | Chuyển 3.000đ | `PAID`, giao dịch `OVERPAID`, cần hoàn 1.000đ |
| 4 | Chuyển hai lần 2.000đ | Lần hai là `DUPLICATE_PAYMENT` |
| 5 | Gõ sai một ký tự của mã | `UNMATCHED`. Admin gắn vào đơn, đơn thành `PAID` |
| 6 | **Tắt webhook trên SePay**, chuyển đúng số tiền | Đối soát tìm thấy, đơn `PAID` sau khoảng 6 phút |
| 7 | Tắt webhook, chuyển **1.000đ**. Đợi đối soát ghi nhận (khoảng 6 phút, `amount_received` là 1.000đ). Bật lại webhook và bấm gửi lại đúng giao dịch đó trên SePay | Vẫn chỉ có **một** dòng trong `payment_events`, `amount_received` vẫn là 1.000đ |
| 8 | Để đơn hết hạn rồi mới chuyển | `LATE_CONFIRMED` nếu ghế còn trống |

Dòng 7 là dòng quan trọng nhất. Sau khi chạy xong, so từng giao dịch giữa hai nguồn:

```bash
docker compose exec postgres psql -U eventhub -c "
  SELECT provider_transaction_id, bank_reference, amount, transfer_content, outcome
  FROM payment_events ORDER BY received_at DESC LIMIT 20"
curl -s -H "Authorization: Bearer $SEPAY_API_TOKEN" \
  'https://userapi.sepay.vn/v2/transactions?transfer_type=in&per_page=20' \
  | jq -r '.data[] | [.id, .reference_number, .amount_in, .transaction_content, .account_number, .va] | @tsv'
```

**Xử lý theo kết quả:**

| Thấy gì | Làm gì |
| --- | --- |
| `bank_reference` trùng `reference_number` ở mọi giao dịch | Giả định đúng. Ghi vào `scenarios.md` #129 |
| Có giao dịch không có mã tham chiếu, nhưng thời gian và nội dung giống nhau | Phương án dự phòng trong `_bank_reference` đang hoạt động. Ghi lại ngân hàng nào |
| Mã giống nhau nhưng nội dung khác nhau, không kể khoảng trắng và dấu câu | Giao dịch không có mã đơn sẽ hiện hai lần cho admin, vì `_identity` so nội dung. Ghi lại ngân hàng nào và sửa `_identity` trước khi mở bán |
| Cùng một giao dịch mà mã **khác** nhau | **Dừng ra mắt.** Đổi luật: đối soát không tự cộng giao dịch vào đơn đã có sẵn một giao dịch cùng số tiền, mà gắn cờ cho admin |

**Đạt khi** cả tám dòng đúng, với tiền từ ít nhất hai ngân hàng, và đã hoàn lại hết tiền thử.

### 7.2 Pháp lý và kế toán

🔴 · bắt đầu **ngay từ bây giờ**, vì phần này chờ lâu nhất

> Đây là danh sách câu hỏi để mang tới luật sư và kế toán, không phải tư vấn pháp lý. Người viết chưa đọc được toàn văn hai luật liên quan, chỉ đọc một phần nghị định, bài phân tích và tin báo chí ([Phụ lục F](#phụ-lục-f-nguồn-và-mức-độ-kiểm-chứng)).

| Câu hỏi | Vì sao phải hỏi | Ảnh hưởng tới code |
| --- | --- | --- |
| EventHub có phải "nền tảng thương mại điện tử trung gian" không? Cần pháp nhân và đăng ký với Bộ Công Thương trước khi hoạt động không? | Luật Thương mại điện tử 2025 có hiệu lực từ 01/07/2026. Định nghĩa "nền tảng cho người khác mở tài khoản để bán" rất giống EventHub | Không có, nhưng có thể **chặn ngày ra mắt** |
| Phải xác minh organizer thế nào? | Theo tin báo chí dẫn lời Bộ Công Thương, người bán chỉ được hoạt động sau khi xác thực danh tính điện tử | Bảng `organizer_profiles` (tên pháp lý, mã số thuế, giấy tờ). Admin chỉ cấp role sau khi kiểm tra |
| Thu tiền của khách rồi trả lại cho organizer thì cần hợp đồng và giấy phép gì? | Tiền vé vào tài khoản của bạn trước | Báo cáo quyết toán theo show |
| Ai xuất hoá đơn vé, loại hoá đơn nào, thuế suất nào? | Câu này chỉ kế toán trả lời được | Có thể phải nối với dịch vụ hoá đơn điện tử |
| Được miễn những nghĩa vụ nào về dữ liệu cá nhân? | Doanh nghiệp nhỏ và khởi nghiệp được miễn một số nghĩa vụ trong 5 năm từ 01/01/2026. Quyền này mất đi khi xử lý dữ liệu **nhạy cảm** hoặc từ 100.000 người trở lên | Thông tin tài khoản ngân hàng và lịch sử giao dịch nằm trong danh sách nhạy cảm. Câu trả lời quyết định có bật [3.8](#38-báo-khách-khi-tiền-có-vấn-đề) mục 3 hay không |
| Có phải nộp hồ sơ chuyển dữ liệu ra nước ngoài không? | Resend lưu dữ liệu ở Mỹ. Cloudflare, Sentry, Grafana, VPS Singapore đều ở nước ngoài. Hạn nộp là 60 ngày từ khi bắt đầu chuyển | Có thể phải đổi sang nhà cung cấp trong nước |
| Organizer cần giấy phép biểu diễn nào, và EventHub phải kiểm tra tới đâu? | Tránh bán vé cho sự kiện chưa được phép tổ chức | Thêm mục "số văn bản chấp thuận" vào bước duyệt sự kiện |

**Quyền của khách đối với dữ liệu, kèm thời hạn theo Nghị định 356/2025.** Phải xác nhận đã nhận yêu cầu trong 2 ngày làm việc.

| Quyền | Thời hạn | Cách làm |
| --- | --- | --- |
| Xem, sửa | 10 ngày | `GET /me`, `/me/orders`, `/me/tickets`; `PATCH /me` cho họ tên ([3.14](#314-các-luật-nghiệp-vụ-nhỏ)) |
| Xoá | 20 ngày | Ẩn danh thay vì xoá, vì đơn và giao dịch phải giữ cho kế toán |
| Rút lại đồng ý | 15 ngày | Như xoá |

Câu lệnh ẩn danh một tài khoản, chạy sau khi đã xác minh đúng người yêu cầu:

```sql
BEGIN;
UPDATE users SET email = 'deleted-' || id || '@invalid', full_name = 'Deleted user',
       password_hash = 'deleted', tokens_valid_after = now() WHERE id = :user_id;
DELETE FROM password_reset_tokens WHERE user_id = :user_id;
COMMIT;
```

Bảng `refund_accounts` chưa có. Khi làm [3.8](#38-báo-khách-khi-tiền-có-vấn-đề) mục 3 thì thêm vào trước `COMMIT` một lệnh xoá các dòng của những đơn thuộc khách này.

Khi số yêu cầu quá vài lần mỗi tháng thì làm thành `DELETE /me`.

**Kiểm tra.** Với mỗi câu hỏi trong bảng đầu: ai trả lời, ngày nào, văn bản lưu ở đâu. Chạy thử câu lệnh ẩn danh trên staging với một tài khoản có đơn `PAID`: đăng nhập không được nữa, nhưng doanh thu của show không đổi. Đã thử trên máy dev ngày 25/12/2026: phiên đang mở và mật khẩu cũ đều nhận 401, trang admin của đơn ghi “Deleted user”, doanh thu như trước.

**Đạt khi** có câu trả lời bằng văn bản cho từng câu hỏi, điều khoản và chính sách dữ liệu đã đăng, và có hợp đồng mẫu với organizer.

### 7.3 Rà soát bảo mật

🔴 · 1 ngày

**Cách làm và kiểm tra.** Làm trên production, trước khi công khai địa chỉ:

- [ ] **Cổng mở:** `nmap -Pn -p- <IP>` chỉ thấy 22.
- [ ] **TLS:** https://www.ssllabs.com/ssltest đạt A trở lên.
- [x] **Thư viện:** `uv audit --no-dev --preview-features audit-command` không có lỗ hổng (ngày 13/12/2026: 73 gói, sạch; ngày 21/12/2026: 80 gói, sạch). CI chạy lệnh này ở mỗi lần push.
- [ ] **Image:** workflow `scan` ([`scan.yml`](../.github/workflows/scan.yml)) xanh ngay trước khi mở bán: Trivy không thấy lỗi HIGH, CRITICAL nào đã có bản vá, với cả sáu image trong `compose.prod.yml`. Workflow tự chạy sáng thứ Hai. Ngoại lệ nằm trong `.trivyignore.yaml`, mỗi dòng có hạn. Đừng dùng các bản `0.69.4` tới `0.69.6`, chúng nằm trong vụ tấn công tháng 3/2026.
  - **21/12/2026, máy dev.** Trivy 0.77.0 (`sha256:6c905f47…7f54a36`, cùng digest ở Docker Hub và GHCR), quét file của `docker save` bằng `--input` thay vì cho Trivy mở `docker.sock`. Image app và Postgres build từ HEAD, trên base image mới nhất (19/12).
    - App: 5 lỗi, đều ở bản pip có sẵn trong base image (`pip/_vendor`: urllib3 2.7.0, msgpack 1.1.2, setuptools 70.3.0). `.venv` của app sạch, khớp `uv audit`. Đã gỡ pip khỏi image chạy: còn 0. Image vẫn qua hai bước kiểm tra của CI.
    - nginx: bản alpine có 9 lỗi ở busybox, bản Debian `nginx:1.30` không có lỗi nào, cùng nginx 1.30.9 và cùng module. Đã đổi sang bản Debian, cả trong CI; bước kiểm tra nginx của CI cho kết quả như cũ.
    - cloudflared: 9 lỗi ở 2026.12.0, 0 ở 2026.12.2. alloy: 10 lỗi ở v1.22.1, 3 ở v1.23.0; `alloy validate` với cấu hình của mình đạt. redis 8: 0.
    - Postgres: base image mới đã sửa hết lỗi ở gói Debian. Còn 30, đều là thư viện chuẩn Go trong `gosu` (bản mới nhất, 1.20, vẫn build bằng Go 1.24.6). `govulncheck -mode=binary` với gosu: 0 lỗi nằm trên đường code gosu gọi tới. Coi là ngoại lệ: quét image Postgres với `--skip-files usr/local/bin/gosu`, rồi chạy govulncheck cho gosu.
    - Còn lại, chờ upstream: alloy v1.23.0 có `golang.org/x/net` 0.63.0 (CVE-2026-97044, tốn CPU khi xử lý tên miền; govulncheck xác nhận alloy có gọi tới), và `login`, `passwd` của Ubuntu (CVE-2026-150246). Rủi ro thấp: alloy không nhận kết nối từ ngoài, chỉ gọi tới các địa chỉ trong cấu hình. Dependabot đề xuất bản mới mỗi tuần.
    - Quét lại ngày 24/12/2026: app, nginx, redis, cloudflared 0; alloy vẫn ba lỗi trên.
- [x] **Bí mật trong git:** lệnh gitleaks ở [0.3](#03-nơi-cất-bí-mật) (ngày 13/12/2026: 34 commit, sạch). Ngày 21/12/2026, 142 commit: một phát hiện, là secret mẫu công khai trong tài liệu Svix mà `tests/test_mailer.py` dùng để kiểm hàm xác minh webhook, không phải khoá thật. Fingerprint của nó nằm trong `.gitleaksignore`, quét lại thì sạch. Chạy image với `--network none` để công cụ không gửi được gì ra ngoài. Từ 24/12/2026 CI quét lại toàn bộ lịch sử ở mỗi lần push.
- [ ] **Quyền DB:** app không đổi được cấu trúc bảng, không chạy được lệnh trên máy chủ ([4.2](#42-compose-cho-production)).
- [x] **Xem dữ liệu của người khác:** với mỗi endpoint có `{id}`, có một test gọi bằng tài khoản khác và nhận 404 hoặc 403. Liệt kê từng endpoint và tên test vào một bảng; dòng nào trống thì viết thêm test. **Đã làm ngày 21/12/2026:** bảng là `ROUTES` trong `tests/test_access.py`, đủ 45 endpoint. Mỗi endpoint được gọi bằng organizer khác, khách khác, nhân viên soát vé, và cả organizer của show với những thứ của khách và của admin, luôn kèm body hợp lệ để lỗi 422 không che mất kiểm tra quyền (`test_no_one_reaches_what_is_not_theirs`). `test_every_endpoint_with_an_id_has_a_row` làm CI hỏng khi có endpoint mới mà chưa có dòng. Đã thử ngược: bỏ kiểm tra chủ sự kiện, chủ hold, chủ đơn hoặc quyền admin thì test hỏng. Token hàng chờ có hai lớp bảo vệ, chỉ bỏ cả hai thì mới lộ.
- [x] **Token:** token hết hạn, token sửa một ký tự, token `alg: none`, token hàng chờ dùng làm token đăng nhập đều nhận 401. `test_forged_expired_and_borrowed_tokens_do_not_sign_in` thử thêm token ký bằng khoá khác và token xác minh email. Đã thử ngược: bỏ kiểm tra hạn, hoặc bỏ kiểm tra chữ ký, thì test hỏng.
- [x] **Upload:** file SVG, file HTML đổi đuôi thành `.png`, ảnh 6 MB đều bị từ chối. `test_poster_upload_checks_content_and_size`: loại ảnh đoán theo nội dung tệp, không theo tên hay `Content-Type`, và mọi tệp trên 5 MB nhận `FILE_TOO_LARGE`. Đã thử ngược: để hàm đoán loại nhận mọi tệp thì test hỏng.
- [ ] **Giới hạn tần suất:** lần đăng nhập sai thứ 11 nhận 429, đúng từ một IP thật. Đã có test (`test_wrong_passwords_block_that_ip_but_not_the_account_owner`); còn thử qua nginx và Cloudflare ở production.
- [ ] **Làm sập bằng đăng nhập:** gửi 100 request đăng nhập cùng lúc từ một máy. Không container nào khởi động lại ([1.3](#13-đăng-nhập-dồn-không-làm-sập-máy-chủ)).
- [x] **CodeQL và Dependabot** trên GitHub không còn cảnh báo mở. Ngày 24/12/2026: 0, kể cả phần quét bí mật. Xem lại ngay trước khi mở bán.
- [ ] Nhờ **một người khác** thử phá trong nửa ngày.

**Đạt khi** mọi ô đã tick, và mọi phát hiện đã sửa hoặc ghi rõ lý do chấp nhận.

### 7.4 Diễn tập sự cố

🔴 · 1 ngày · trên staging, trong lúc bài k6 đang chạy

**Cách làm và kiểm tra.**

| # | Gây sự cố | Phải thấy |
| --- | --- | --- |
| 1 | `docker compose kill api_a` | Dưới 0,5% request lỗi. `docker compose up -d api_a` là trở lại bình thường |
| 2 | `docker compose kill worker` ngay sau vài đơn `PAID`, bật lại sau 2 phút | Mọi đơn `PAID` có đủ vé, không vé nào trùng. Có cảnh báo |
| 3 | `docker compose stop redis` 2 phút | Show không bật hàng chờ vẫn bán. Hàng chờ trả 503. Bật lại thì vị trí còn nguyên |
| 4 | `docker compose restart postgres` | Lỗi trong vài giây rồi tự hết, không phải khởi động lại app |
| 5 | Đổi `SEPAY_WEBHOOK_SECRET` thành sai trong 15 phút | Đơn vẫn `PAID` nhờ đối soát. Có cảnh báo 401 |
| 6 | Tắt cả webhook lẫn API của SePay trong 1 giờ, rồi bật lại | Đơn hết hạn. Sau đó `sweep_transfers` ghi nhận lại toàn bộ tiền, không sót |
| 7 | Đổi `SMTP_PASSWORD` thành sai trong 30 phút | Khách vẫn thấy vé trong app. Sửa lại thì email tự gửi bù |
| 8 | Deploy một bản hỏng | Tự quay về bản cũ, không request nào lỗi |
| 9 | Coi như mất VPS | Dựng lại trên máy mới từ bản sao lưu. Ghi lại thời gian |

Sau **mỗi** sự cố, chạy `check.sql`: mọi dòng phải bằng 0.

**Kết quả trên staging, 24 và 25/12/2026.** Có 50 tới 60 request mỗi giây trong lúc gây sự cố, và `check.sql` bằng 0 sau mỗi lần.
- [x] Dòng 1. Một bản API bị `kill`, một bản khác chết giữa chừng: 1 request lỗi trên 11.252 (0,009%). Bản chết được bật lại thì khoẻ sau 5 tới 6 giây, nhưng nginx gọi địa chỉ cũ tới giây thứ 19. Sau khi có `resolver_timeout 2s` ở `ops/nginx/nginx.conf`, làm lại hai lần với 9.006 request: không request nào lỗi 5xx, nginx dùng lại bản đó sau 2 tới 3 giây kể từ lúc bật, kể cả khi nó đổi địa chỉ. Một khách bỏ giữ ghế đúng lúc bản API chết nhận `409 HOLD_NOT_ACTIVE`: nginx đã gửi lại yêu cầu cho bản khác, còn ghế thì đã nhả từ lần đầu.
- [x] Thêm: một bản website bị `kill`, hai lần. Không trang nào lỗi, bản đó được dùng lại sau 1 tới 4 giây.
- [x] Thêm: tắt cả hai bản website khoảng 12 giây. 49 trên 817 request nhận trang “EventHub đang bận” kèm `Retry-After`, API không lỗi. Cảnh báo `The website does not open` ([D.11](#d11-trang-web-không-mở-được)) lên log ở lần đo thứ 10 liên tiếp, tức sau khoảng 10 phút, nên lần tắt ngắn này không báo gì. Chưa ai thấy email Sentry của cảnh báo này: muốn thử thì để website tắt hơn 10 phút.
- [x] Dòng 2. Worker chết ngay sau 2 đơn `PAID`, 3 đơn nữa trả tiền trong lúc nó chết. Bật lại sau 2 phút: 1,3 giây sau có đủ 10 vé cho 10 ghế, 5 email gửi đủ, không cái nào trùng. Cảnh báo không kịp tới trong 2 phút: Sentry cần 3 tới 5 phút để nhận ra worker đã ngừng, đã thử riêng ở [5.3](#53-kiểm-tra-từ-bên-ngoài).
- [x] Dòng 3. Redis dừng 2 phút: hàng chờ trả 503 trong dưới 0,1 giây, sơ đồ ghế và giữ ghế vẫn chạy. Bật lại thì 300 số thứ tự còn nguyên, và 5 giây đầu không request nào lỗi.
- [x] Dòng 4. Khởi động lại PostgreSQL hai lần, mỗi lần nó vắng 1,5 giây. 52 trên 4.893 và 48 trên 3.065 request nhận 503, tất cả trong 3 giây đầu. Không phải khởi động lại app. Khách trả tiền đúng lúc đó vẫn có đủ vé: webhook nhận 503, gửi lại 1 giây sau thì được nhận (SePay thật gửi lại sau 1 phút). Mọi lượt giữ ghế đã trả `201` đều còn trong database. Một email gửi xong đúng lúc PostgreSQL tắt nên không ghi lại được: worker gửi lần nữa sau 5 phút, cùng khoá chống gửi trùng ([3.2](#32-email-tiếng-việt-qua-outbox-và-resend)).
- Dòng 5, 6, 7 thử mà không sửa `.env.app`: tắt worker thật, rồi chạy chính code đó trong container `api_d` với một giá trị sai (`docker exec -e`). Webhook và API của SePay là đồ giả, vì không tắt được SePay. Không chạy k6 cùng lúc: ba dòng này thử tiền và email, không thử tải. Thời gian hỏng là 7, 15 và 7 phút, ngắn hơn trong bảng. Các mốc trong code còn ngắn hơn: 5 phút trả tiền, 6 phút gia hạn, 10 phút giữa hai lượt quét.
- [x] Dòng 5. Webhook ký bằng khoá khác bị 401 cả 8 lần. Hai đơn vẫn `PAID` và có vé, 5,7 phút sau khi khách trả tiền, nhờ đối soát. Khoá đúng trở lại, SePay gửi lại webhook cũ: nhận 200, không đổi gì. **Không có cảnh báo nào**, vì 401 chỉ ghi ở mức INFO. Đã thêm cảnh báo ở [5.5](#55-cảnh-báo).
- [x] Dòng 6. Không có webhook, API của SePay trả 503 rồi không trả lời. Bốn đơn đã chuyển tiền hết hạn sau đúng 12 phút, 8 ghế bán lại ngay. Một đơn khác được trả tiền lúc SePay chưa chạy lại: `PAID` 5,0 phút sau khi khách trả tiền, không hết hạn. SePay chạy lại 7,3 phút thì mọi khoản tiền đã được ghi, không sót, không trùng, kể cả khoản chuyển từ một giờ trước: hai đơn còn ghế thì có vé, hai đơn mà ghế đã bán cho người khác thì thành `NEEDS_REFUND`, khách nhận email xin số tài khoản.
- [x] Dòng 7. Khoá SMTP sai trong 7 phút: khách vẫn thấy vé trong app. Khoá đúng trở lại thì ba email hỏng tự đi, hai cái sau 4 tới 6 giây, cái muộn nhất sau 2,6 phút. Mục [D.4](#d4-khách-không-nhận-được-email) đã sửa: trong 4 giờ đầu, email hỏng chưa có trong `GET /admin/outbox`.
- [x] Dòng 8. Bản hỏng của PR #20: tự quay về bản cũ sau 27 giây, 0 trên 4.302 request lỗi ([4.6](#46-deploy-tự-động-và-quay-lui)).
- [ ] Dòng 9. Chưa thử.

**Đạt khi** chín dòng đều đúng, và [Phụ lục D](#phụ-lục-d-sổ-tay-xử-lý-sự-cố) đã sửa theo những gì bạn học được.

### 7.5 Bán thử

🔴

**Cách làm.** Một sự kiện thật, nhỏ (dưới 100 vé), organizer quen biết, khách biết trước đây là lần đầu.

**Kiểm tra, trong và sau khi bán:**
- [ ] Trả lời một email của hệ thống: thư tới hộp `SUPPORT_EMAIL`, và có người đọc hộp này mỗi ngày.
- [ ] Có số điện thoại hoặc kênh chat để khách hỏi, và bạn trực suốt thời gian bán.
- [ ] Mỗi sáng: `daily_money.sql` khớp sao kê ngân hàng tới từng đồng.
- [ ] Ghi lại **mọi** lần phải mở `psql`. Mỗi lần như vậy là một tính năng còn thiếu.
- [ ] Đêm diễn: soát vé bằng ít nhất hai điện thoại, có sẵn danh sách vé in ra giấy phòng khi mất mạng.
- [ ] Trả tiền cho organizer, có biên bản đối soát hai bên ký.

**Đạt khi** 100% đơn kết thúc đúng trạng thái, không khách nào mất tiền, không lần nào phải sửa tay dữ liệu.

### 7.6 Ngày mở bán lớn

🔴 · dùng lại cho mọi đợt bán từ 1.000 khách trở lên

**Cách làm và kiểm tra.** Đi theo bảng, người làm ghi giờ và ký tên vào từng dòng.

| Khi nào | Việc |
| --- | --- |
| Trước 7 ngày | Chạy lại bài đo ở 6.2 với gấp đôi số khách dự kiến. Xin Resend nâng giới hạn nếu cần gửi nhiều hơn 10 email mỗi giây. Kiểm tra gói SePay đủ số giao dịch |
| Trước 24 giờ | **Ngừng deploy.** Bật `queue_enabled`, đặt `sale_starts_at`. Sao lưu đầy đủ. Nhắc khách đăng nhập và xác minh email trước |
| Trước 1 giờ | Nâng cấu hình VPS nếu cần. Kiểm tra: `/health/ready`, đĩa trống trên 40%, `outbox_pending` bằng 0, mua thử một vé 2.000đ từ điện thoại |
| Giờ mở bán | Nhìn bảng "Đợt mở bán". Một người theo dõi hệ thống, một người trả lời khách |
| Trong lúc bán | Chậm thì **giảm** tốc độ cho vào, không tăng ([D.3](#d3-hệ-thống-chậm-trong-lúc-bán)). Không sửa code |
| Sau 2 giờ | `check.sql`, `GET /shows/{id}/funnel`, xử lý mọi đơn bị gắn cờ |
| Sáng hôm sau | Đối chiếu tiền. Viết nửa trang: điều gì tốt, điều gì hỏng, sửa gì trước đợt sau |

**Đạt khi** đợt bán kết thúc mà không ai phải sửa code hay dữ liệu, tiền khớp sao kê, và bản rút kinh nghiệm đã viết xong.

### Cổng 7

EventHub là một sản phẩm thật khi:
- [ ] Mọi bước 🔴 đã tick.
- [ ] Đã có một sự kiện thật bán xong, diễn xong, trả tiền xong.
- [ ] Người khác có thể trực thay bạn một ngày, chỉ với tài liệu này.

---

## Giai đoạn 8: Mở rộng lên 10.000–30.000 người

⚪ Bắt đầu khi có hợp đồng cho một sự kiện cỡ này, trước ngày bán ít nhất 6 tuần. Phân tích gốc nằm ở [scaling.md](scaling.md). Phần này cập nhật nó bằng số đo mới.

### 8.1 Tính dung lượng

**Cách làm.** Điền số của đợt bán vào các công thức này, **sau khi** đo lại trên VPS thật:

| Đại lượng | Công thức | 10.000 người | 30.000 người |
| --- | --- | --- | --- |
| Lượt poll mỗi giây | Số người chờ ÷ 60 (người ở xa poll mỗi phút), cộng khoảng 200 của những người gần tới lượt | 370 | 700 |
| Process API cho việc poll | Lượt poll ÷ số đo được mỗi process: khoảng 600 trên staging với bốn bản ([6.2](#62-đo-mốc-1000-khách-trên-staging)) | 1 | 2, và 3 ở phút mở bán (tối đa 1.500 lượt mỗi giây của người vào sớm). Đang chạy 4 |
| Phút để mọi người vào hết | Số người ÷ tốc độ cho vào ÷ 60 | 8 phút với 20 người/giây | 25 phút với 20 người/giây |
| Kết nối Postgres | Số process × `DB_POOL_SIZE` | 75: bốn API và worker, mỗi process 15 | Trên 90 thì cần [8.3](#83-pgbouncer-và-postgres-riêng) |
| Email trong giờ đầu | Số đơn dự kiến ÷ 10 email mỗi giây | | 10.000 email mất khoảng 17 phút |

Kết luận từ số đo: phần khó không phải là Postgres, vì hàng chờ đã giữ tải ghi ở mức cố định. Sau bước 6.3, **không cần** đổi kiến trúc cho 30.000 người.

**Kiểm tra.** Chạy `poll.js` trên VPS thật để lấy số lượt poll của một process, và `on_sale.js` để lấy số đơn mỗi giây trước khi p95 vượt 500 ms.

**Đạt khi** bảng đã điền bằng số đo trên VPS, không phải số trên máy dev.

### 8.2 Nhiều máy chạy app

**Vì sao.** Một VPS là một điểm chết duy nhất, và không thêm được CPU ngay trong lúc bán.

**Cách làm.**
1. Chia ba loại máy, nối bằng mạng riêng của nhà cung cấp:

| Máy | Chạy |
| --- | --- |
| Cửa vào (1 máy, thêm 1 máy dự phòng) | nginx, cloudflared |
| App (2–4 máy) | `api_a` tới `api_d`; mở cổng **chỉ trên IP mạng riêng** |
| Dữ liệu | Postgres, Redis, worker, pgBackRest |

2. nginx ở cửa vào liệt kê mọi container API: `server 10.0.0.11:8001; server 10.0.0.11:8002; ...`.
3. **Đừng dùng nhiều bản `cloudflared` để chia tải.** Theo tài liệu Cloudflare, request luôn đi tới bản sao gần nhất về địa lý; bản sao chỉ để dự phòng. nginx mới là nơi chia tải.
4. `deploy.sh` chạy lần lượt trên từng máy app. Chỉ máy đầu tiên chạy migration.
5. `set_real_ip_from` và `FORWARDED_ALLOW_IPS` phải đổi theo dải IP mới.

**Kiểm tra.**
- [ ] Tắt hẳn một máy app giữa bài k6: dưới 1% request lỗi, rồi trở lại 0 trong 5 giây.
- [ ] Thêm một máy app mới và nhận tải trong dưới 15 phút.
- [ ] Từ Internet không vào được cổng nào của máy app và máy dữ liệu.

**Đạt khi** mất bất kỳ máy app nào cũng không cần bạn can thiệp.

### 8.3 PgBouncer và Postgres riêng

🧪 phần PgBouncer

**Khi nào.** Tổng số process × `DB_POOL_SIZE` vượt 90.

**Cách làm.**
1. Chép `ops/pgbouncer/` từ [C.11](#c11-pgbouncer). Chế độ `transaction`, `max_prepared_statements = 200`.
2. Đổi `DATABASE_URL` sang `pgbouncer:6432`. **Không phải sửa app.** Cả bộ test đã chạy qua PgBouncer 1.26 ở chế độ này và đạt hết. Không cần tắt bộ nhớ đệm prepared statement như cách thứ nhất trong `scaling.md` S2.
3. Các việc phải nối **thẳng** vào Postgres: migration, `pg_dump`, và giám sát.
4. Postgres chuyển sang máy riêng 8 vCPU / 32 GB, hoặc dịch vụ quản lý sẵn. Nhà cung cấp phải có **PostgreSQL 18**, vì mọi bảng dùng `uuidv7()`.
5. Thêm một bản sao chờ sẵn (standby). Mất máy chính thì chuyển sang nó trong vài phút thay vì khôi phục từ R2.

**Kiểm tra.**
- [ ] `uv run pytest` với `TEST_DATABASE_URL` trỏ vào PgBouncer: đạt hết.
- [ ] Trong bài k6: `SELECT count(*) FROM pg_stat_activity` không vượt `default_pool_size` cộng vài kết nối.
- [ ] Ngắt máy Postgres chính ở staging: bán lại được trong thời gian đã đặt mục tiêu.

**Đạt khi** ba mục trên đúng, và RTO mới đã ghi vào README.

### 8.4 Redis dự phòng

**Vì sao (S3).** Redis sập thì hàng chờ dừng, đợt bán đứng lại.

**Cách làm.** Dùng dịch vụ Redis quản lý sẵn có tự chuyển đổi, nối bằng `rediss://`. Không phải sửa app: `REDIS_URL` nhận địa chỉ mới. Tự dựng Sentinel chỉ khi không có lựa chọn nào khác, vì nó thêm ba tiến trình phải trông nom.

**Kiểm tra.**
- [ ] Ngắt máy Redis chính giữa bài k6: hàng chờ lỗi dưới 30 giây rồi chạy tiếp, số thứ tự của khách không đổi.
- [ ] Không khách nào nhận số thứ tự trùng nhau.

**Đạt khi** đợt bán thử đi qua một lần chuyển đổi Redis mà khách chỉ thấy vị trí đứng yên vài giây.

### 8.5 Hàng chờ chỉnh được trong lúc bán

**Vì sao (S4).** Tốc độ cho vào nằm trong biến môi trường, đổi là phải khởi động lại. Hết vé thì 20.000 người vẫn ngồi chờ vô ích (phần này đã sửa, xem mục 2).

**Cách làm.**
1. **Tốc độ theo từng show.** `PUT /admin/shows/{id}/queue` `{admit_per_second, paused}` ghi vào khoá Redis `queue:{show}:rate`. Script Lua đọc khoá này, không có thì dùng `QUEUE_ADMIT_PER_SECOND`. Đặt `paused` là tạm dừng cho vào.
2. **Báo hết vé. Đã làm ngày 27/12/2026.** Không còn ghế trống và ghế đang giữ thì poll trả `{"status": "SOLD_OUT"}` và trang web ngừng poll. Hết ghế trống nhưng còn ghế đang giữ thì vẫn là `WAITING`, kèm `"only_held_left": true`, vì ghế đó có thể quay lại.
   - Không cần worker hay khoá Redis như dự tính ban đầu: mỗi process API vốn đọc lại show 2 giây một lần cho mọi lượt poll, nay câu đọc đó hỏi thêm còn ghế không.
   - Hàng chờ giữ nguyên. Ghế quay lại (admin huỷ đơn, organizer mở ghế đã khoá) thì ai bấm "Kiểm tra lại" vẫn còn chỗ cũ.
   - Trước giờ mở bán thì không báo, vì organizer có thể khoá hết ghế trong lúc chuẩn bị.
   - Test: `test_the_waiting_room_says_when_the_show_is_sold_out`, `test_a_show_is_not_sold_out_before_its_sale_opens`.
3. **CAPTCHA ở cửa hàng chờ** cho show lớn: cột `shows.captcha_required`. `POST /shows/{id}/queue` gọi `verify_captcha(..., action="queue")`. Khác với lúc đăng ký, ở đây Cloudflare không trả lời thì **cho qua** và ghi log: chặn lại sẽ làm đứng cả đợt bán, trong khi email đã xác minh vẫn còn là một lớp chặn.
4. **Thử tải `open()`:** 30.000 người vào hàng trước giờ mở bán sẽ được trộn trong một lệnh Lua. Đo thời gian Redis đứng.

**Kiểm tra.**
- [ ] Đổi tốc độ từ 20 lên 50 giữa bài k6: số người được vào mỗi giây đổi theo trong 5 giây, không khởi động lại gì.
- [x] Bán hết một show nhỏ: mọi người đang chờ nhận `SOLD_OUT` ở lượt poll kế tiếp, chậm nhất khoảng 1 phút với người ở xa. Mốc cũ là 15 giây, từ lúc ai cũng poll ít nhất 10 giây một lần; poll dày trở lại chỉ để báo sớm hơn thì tốn gấp bốn lần tải.
- [ ] `open()` với 30.000 người dưới 200 ms.

**Đạt khi** bạn điều khiển được cả đợt bán từ trang admin, không cần vào máy chủ.

### 8.6 Đo 10.000 rồi 30.000

**Cách làm.**
1. Chạy **đồng thời** hai kịch bản, vì 30.000 người dùng ảo đầy đủ sẽ quá sức máy chạy k6:
   - `poll.js` với tốc độ bằng số lượt poll ở 8.1, cho phần đông đang chờ.
   - `on_sale.js` với 2.000 người, cho phần được vào mua.
2. Đo phần CDN riêng, với tần suất thấp, để biết tỉ lệ `HIT`. Đừng dội tải lớn qua Cloudflare khi chưa hỏi họ.
3. Tăng dần `admit_per_second` (20, 50, 100, ...) tới khi p95 của `POST /holds` chạm 500 ms. Dùng 60% con số đó cho ngày bán thật.
4. Trong lúc chạy ở mức 30.000, làm lại sự cố 1, 3 và 4 của [7.4](#74-diễn-tập-sự-cố).

**Kiểm tra.**
- [ ] p95 của poll dưới 200 ms, của giữ ghế và tạo đơn dưới 500 ms, lỗi dưới 1%.
- [ ] `check.sql` toàn số 0.
- [ ] Tỉ lệ `HIT` của các GET công khai từ 90% trở lên.
- [ ] Kết quả ghi vào README và `scaling.md`, kèm cấu hình máy và chi phí một ngày chạy.

**Đạt khi** cả bốn mục đúng ở mức 30.000, ba lần liên tiếp.

---

## Phụ lục A: Đối chiếu với các tài liệu cũ

### Các mục trong bản đánh giá ngày 13/12/2026

| Mục | Nội dung | Bước |
| --- | --- | --- |
| 1 | Xuống dòng trong tiêu đề làm mất email vé | 1.5 |
| 2 | SMTP chậm làm kẹt việc nhả ghế | 1.4 |
| 3 | Một giao dịch lỗi chặn cả lượt đối soát | 1.2 |
| 4 | SMTP không kiểm tra chứng chỉ | 1.5 |
| 5 | Production khởi động khi thiếu cấu hình | 1.6 |
| 6 | Không lưu admin nào đã làm gì | 1.8 |
| 7 | Sơ đồ ghế nặng, không nén | 4.3, 4.5, 6.4 |
| 8 | Đăng nhập giữ kết nối DB | 1.3 |
| 9 | Dữ liệu xấu trả 500 | 1.7 |
| 10 | Compose dev mở cổng ra ngoài | 1.12 |
| | README cũ, Dockerfile rỗng, chưa có CI, k6, nginx, backup | 2.1–2.4, 4.3, 4.8, 6.1 |
| | SePay chưa kiểm chứng | 1.1, 1.2, 7.1 |
| | `/health/ready` trả 503 khi Redis sập | 1.9 |

### Phát hiện thêm khi viết tài liệu này

| Nội dung | Bước |
| --- | --- |
| Một lần chuyển tiền tính hai lần, vé nửa giá | 1.1 |
| 60 request đăng nhập làm sập API | 1.3 |
| API SePay v1 không còn được phát triển | 1.2 |
| App kết nối Postgres bằng superuser | 4.2 |
| Thêm show chen vào lúc gửi duyệt | 1.11 |
| Admin không tìm được đơn hay user | 3.9 |
| Không khoá được ghế không bán | 3.15 |
| Log mức `INFO` của API bị bỏ hết | 5.1 |

### scaling.md

| Mã | Nội dung | Bước |
| --- | --- | --- |
| S1 | Poll đọc Postgres | 6.3 |
| S2 | Pool kết nối | 1.7, 8.3 |
| S3 | Redis lỗi lúc mở bán | 1.9, 4.5, 8.4 |
| S4 | Tốc độ cho vào cố định, hết vé không báo | 8.5 |
| S5 | Mọi request đọc đi tới app | 4.5, 6.4 |
| S6 | Đăng nhập dồn | 1.3, 3.5 |
| S7 | Bot chiếm chỗ | 3.3, 3.4, 8.5 |
| S8 | Không chạy được nhiều máy | 3.1, 4.3, 8.2 |
| S9 | Phụ thuộc bên ngoài | 1.2, 1.4, 3.13 |

### Các mục ⚠️ trong scenarios.md

| # | Bước | # | Bước | # | Bước |
| --- | --- | --- | --- | --- | --- |
| 15 | 3.2 | 50 | 3.14 | 121 | 3.8 |
| 16 | 3.2 | 53 | 3.12 | 127 | 1.2 |
| 17 | 3.5 | 58 | 3.14 | 128 | 1.2 |
| 22 | 3.5 | 59 | 3.14 | 129 | 1.1, 7.1 |
| 23 | 3.14 | 62 | 3.14 | 135 | 3.14 |
| 24 | 3.14 | 76 | 1.10 | 136 | 3.8 |
| 28 | 3.14 | 80 | 3.7 | 140 | 3.9 |
| 36 | 3.14 | 83 | 3.3, 3.4, 8.5 | 141 | 3.2 |
| 41 | 3.1 | 84 | 3.3 (giảm bớt) | 142 | 3.2 |
| 42 | 3.1 | 94 | 3.13 | 143 | 5.3 |
| 43 | 4.3 | 95 | 7.1 | 153 | Không làm ([E](#phụ-lục-e-những-thứ-cố-ý-không-làm)) |
| 49 | 3.12 | 99 | 5.5 | 154 | 3.11 |
| | | 100 | 4.1 | 155 | Không làm ([E](#phụ-lục-e-những-thứ-cố-ý-không-làm)) |

## Phụ lục B: Biến môi trường

Trên máy chủ có bốn file, quyền `600`. Tách ra để container nào chỉ thấy bí mật của mình: app không cần biết token của Tunnel hay khoá sao lưu. 🔑 là bí mật.

Giá trị có ký tự `$` phải bọc trong nháy đơn, ví dụ `SMTP_PASSWORD='ab$cd'`. Không có nháy thì Compose hiểu `$cd` là tên biến và app chỉ nhận được `ab`. Mật khẩu Postgres nằm trong URL nên chỉ dùng chữ và số: `openssl rand -hex 32`.

### `.env`: Docker Compose đọc, không container nào nhận

| Biến | Ghi chú |
| --- | --- |
| `IMAGE_OWNER` | Tên tài khoản GitHub, viết thường |
| `TAG` | `unused`. `deploy.sh` ghi đè bằng mã commit |
| `TUNNEL_TOKEN` | 🔑 Cloudflare Tunnel |
| `MEDIA_BASE_URL` | Giống trong `.env.app`. Trang web chỉ cho trình duyệt tải ảnh từ địa chỉ này. Trống: từ mọi địa chỉ `https` |
| `MIGRATE_DATABASE_URL` | 🔑 `postgresql+asyncpg://eventhub:...@postgres:5432/eventhub`. User **chủ bảng**, chỉ dùng cho migration |
| `REDIS_PASSWORD` | 🔑 `openssl rand -hex 32`. Trống thì Redis không có mật khẩu. Bật trên máy đang chạy: [4.9](#49-xoay-khoá) |
| `PG_SHARED_BUFFERS`, `PG_CACHE_SIZE` | 25% và 60% RAM: `2GB` và `5GB` cho máy 8 GB |

### `.env.app`: API và worker

| Biến | Bắt buộc ở production | Từ bước | Ghi chú |
| --- | --- | --- | --- |
| `DATABASE_URL` | ✅ | | 🔑 User `eventhub_app`, **không phải** chủ bảng ([4.2](#42-compose-cho-production)) |
| `REDIS_URL` | ✅ | | 🔑 `redis://default:<REDIS_PASSWORD>@redis:6379/0`. Phải có chữ `default`: dạng này chạy được cả khi Redis chưa bật mật khẩu |
| `DB_POOL_SIZE` | | 1.7 | Mặc định 15 mỗi process |
| `JWT_SECRET` | ✅ | | 🔑 `openssl rand -hex 32` |
| `JWT_EXPIRES_SECONDS` | | 3.5 | `604800` (7 ngày) |
| `JWT_STAFF_EXPIRES_SECONDS` | | 3.5 | `43200` (12 giờ) |
| `FRONTEND_URL` | ✅ | 3.2 | `https://<domain>`: địa chỉ trang web, gốc của link trong email |
| `TERMS_VERSION` | ✅ | 3.6 | Ví dụ `2026-12` |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER` | ✅ | 3.2 | `smtp.resend.com`, `587`, `resend` |
| `SMTP_PASSWORD` | ✅ | 3.2 | 🔑 API key của Resend |
| `MAIL_FROM` | ✅ | 3.2 | `EventHub <ve@mail.<domain>>` |
| `SUPPORT_EMAIL` | ✅ | 3.2 | `hotro@<domain>`: hộp thư có người đọc, nhận thư khách trả lời và hiện ở chân trang web. Staging (`SENTRY_ENVIRONMENT=staging`) chạy được khi thiếu |
| `RESEND_WEBHOOK_SECRET` | ✅ | 3.2 | 🔑 `whsec_...` |
| `TURNSTILE_SECRET_KEY` | ✅ | 3.4 | 🔑 Từ chối khoá thử `1x`, `2x`, `3x` |
| `TURNSTILE_SITE_KEY` | | 3.4 | Công khai, cùng widget với khoá trên. Thiếu thì app vẫn chạy nhưng không ai đăng ký được trên trang web |
| `S3_ENDPOINT_URL`, `S3_BUCKET` | ✅ | 3.1 | `https://<ACCOUNT_ID>.r2.cloudflarestorage.com`, `eventhub-media` |
| `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY` | ✅ | 3.1 | 🔑 Chỉ bucket ảnh |
| `MEDIA_BASE_URL` | ✅ | 3.1 | `https://media.<domain>`, đúng tên ở Custom Domains của bucket ảnh |
| `SEPAY_WEBHOOK_SECRET`, `SEPAY_API_TOKEN` | ✅ | | 🔑 |
| `SEPAY_API_URL` | | 1.2 | Mặc định `https://userapi.sepay.vn/v2`. Staging với SePay chế độ Test: `https://userapi-sandbox.sepay.vn/v2`, cùng một token tạo trong Test mode (menu API Access). Token và địa chỉ phải cùng môi trường: lệch thì nhận 401, hoặc 200 với danh sách rỗng, và đối soát im lặng không thấy gì |
| `BANK_CODE`, `BANK_ACCOUNT_NUMBER`, `BANK_ACCOUNT_NAME` | ✅ | | BIDV cá nhân: điền số VA |
| `BANK_BIN` | ✅ | 3.13 | 6 số, MB là `970422`, BIDV là `970418` |
| `QUEUE_ADMIT_PER_SECOND` | | | Đặt theo kết quả đo |
| `CACHE_TTL_SECONDS` | | | `2`, hoặc `1` khi có CDN |
| `SENTRY_DSN`, `SENTRY_ENVIRONMENT` | ✅ | 5.2 | `staging` hoặc `production` |
| `SENTRY_TRACES_SAMPLE_RATE` | | 5.2 | `0.05`; giảm còn `0.005` trong đợt bán lớn |

Thiếu một biến ✅ thì app không khởi động, trừ sáu biến có sẵn giá trị mặc định cho máy dev: `DATABASE_URL`, `REDIS_URL`, `SMTP_PORT` (`1025`), `BANK_CODE` (`MBBank`), `BANK_ACCOUNT_NAME` (`EVENTHUB`) và `SENTRY_ENVIRONMENT` (`development`). Quên chúng thì app vẫn chạy với giá trị sai, nên phải tự kiểm tra.

`APP_ENV` và `FORWARDED_ALLOW_IPS` nằm sẵn trong `compose.prod.yml`. `RELEASE` nằm trong image.

### `.env.postgres`

| Biến | Ghi chú |
| --- | --- |
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | 🔑 User chủ bảng, là superuser |
| `PGBACKREST_REPO1_S3_BUCKET` | `eventhub-backup` |
| `PGBACKREST_REPO1_S3_ENDPOINT` | `<ACCOUNT_ID>.r2.cloudflarestorage.com` |
| `PGBACKREST_REPO1_S3_KEY`, `PGBACKREST_REPO1_S3_KEY_SECRET` | 🔑 Chỉ bucket sao lưu |
| `PGBACKREST_REPO1_CIPHER_PASS` | 🔑 `openssl rand -base64 48`. **Mất là mất mọi bản sao lưu** |

### `.env.alloy`

| Biến | Ghi chú |
| --- | --- |
| `GRAFANA_METRICS_URL`, `GRAFANA_METRICS_USER` | Từ trang Prometheus của stack |
| `GRAFANA_LOGS_URL`, `GRAFANA_LOGS_USER` | Từ trang Loki |
| `GRAFANA_TOKEN` | 🔑 Quyền ghi metrics và logs |
| `POSTGRES_MONITOR_URL` | 🔑 `postgresql://monitor:...@postgres:5432/eventhub?sslmode=disable` |
| `REDIS_PASSWORD` | 🔑 Cùng giá trị trong `.env` |

## Phụ lục C: File cấu hình đầy đủ

Các file này được chép tự động từ bản đã chạy thử hoặc đã kiểm tra cú pháp; mức độ kiểm chứng của từng file ở [Phụ lục F](#phụ-lục-f-nguồn-và-mức-độ-kiểm-chứng). Thay `example.com` bằng tên miền của bạn.

### C.1 Dockerfile và .dockerignore

Ở [`Dockerfile`](../Dockerfile) và [`.dockerignore`](../.dockerignore).

### C.2 GitHub Actions

Ở [`ci.yml`](../.github/workflows/ci.yml), [`deploy.yml`](../.github/workflows/deploy.yml) và [`release.yml`](../.github/workflows/release.yml).

### C.3 compose.prod.yml

Ở [`compose.prod.yml`](../compose.prod.yml).

### C.4 nginx

Ở [`ops/nginx/nginx.conf`](../ops/nginx/nginx.conf).

### C.5 Postgres và pgBackRest

Ở [`ops/postgres/`](../ops/postgres): `Dockerfile`, `pgbackrest.conf` và `app-role.sql`.

### C.6 ops/deploy.sh

Ở [`ops/deploy.sh`](../ops/deploy.sh).

### C.7 Alloy

Ở [`ops/alloy/config.alloy`](../ops/alloy/config.alloy) (bước [5.4](#54-số-liệu-và-bảng-theo-dõi)), đã qua `alloy validate` với Alloy v1.23.0, bản đang ghim trong `compose.prod.yml`.

### C.8 Kiểm tra dữ liệu

Ở [`ops/load/check.sql`](../ops/load/check.sql) (bước [6.1](#61-kịch-bản-mở-bán-bằng-k6)). Mỗi dòng là một bất biến và phải bằng 0, dù bài đo đã làm gì. Ghế vừa bán mà worker chưa kịp phát vé không bị tính ([5.5](#55-cảnh-báo)). Worker chạy file này mỗi phút và báo lên Sentry khi một dòng tăng.

### C.9 Báo cáo

Phễu bán vé của một show là `GET /shows/{id}/funnel` ([5.6](#56-theo-dõi-việc-bán-vé)). Tiền theo ngày, để so với sao kê ngân hàng, ở [`ops/reports/daily_money.sql`](../ops/reports/daily_money.sql).

### C.10 Kịch bản k6

Ở [`ops/load/`](../ops/load/) (bước [6.1](#61-kịch-bản-mở-bán-bằng-k6)): `seed.py`, `on_sale.js`, `poll.js`, `crowd.js`. File trong repo là bản đúng; `tests/test_load_seed.py` chạy `seed.py` trong CI.

### C.11 PgBouncer

**`ops/pgbouncer/Dockerfile`**

```dockerfile
FROM postgres:18
RUN apt-get update && apt-get install -y --no-install-recommends pgbouncer && rm -rf /var/lib/apt/lists/*
USER postgres
ENTRYPOINT ["pgbouncer", "/etc/pgbouncer/pgbouncer.ini"]
```

**`ops/pgbouncer/pgbouncer.ini`**

```ini
[databases]
* = host=postgres port=5432

[pgbouncer]
listen_addr = 0.0.0.0
listen_port = 6432
auth_type = scram-sha-256
auth_file = /etc/pgbouncer/userlist.txt
pool_mode = transaction
max_client_conn = 1000
default_pool_size = 20
query_wait_timeout = 5
max_prepared_statements = 200
server_tls_sslmode = disable
admin_users = eventhub
```

File `userlist.txt` nằm cùng thư mục trên máy chủ, **không** vào git: mỗi dòng là `"eventhub_app" "<mật khẩu>"`.

### C.12 app/observability.py

Ở [`app/observability.py`](../app/observability.py): log JSON ([5.1](#51-log-có-cấu-trúc-và-mã-request)), Sentry ([5.2](#52-sentry-báo-lỗi-mà-không-lộ-dữ-liệu-khách)) và số liệu Prometheus ([5.4](#54-số-liệu-và-bảng-theo-dõi)).

## Phụ lục D: Sổ tay xử lý sự cố

In ra giấy. Lúc có sự cố, bạn không nhớ được gì.

Mọi lệnh chạy trong `/srv/eventhub`, bằng user `deploy`, sau khi đã chạy dòng này. Thiếu `TAG` thì `docker compose up` sẽ tìm nhầm image:

```bash
export COMPOSE_FILE=compose.prod.yml TAG=$(cat .release)
```

**Ba câu hỏi đầu tiên, theo thứ tự:** Tiền của khách có an toàn không? Có đang bán trùng không? Khách có biết chuyện gì đang xảy ra không?

### D.1 API không trả lời

1. `curl -s https://api.<domain>/health/ready`. Có trả lời thì vấn đề ở phía người báo.
2. Mở https://www.cloudflarestatus.com.
3. `docker compose ps`. Container nào không `healthy`?

| Thấy gì | Làm gì |
| --- | --- |
| `api_*` khởi động lại liên tục | `docker compose logs --tail 50 api_a`. Vừa deploy xong thì quay lui ([4.6](#46-deploy-tự-động-và-quay-lui)) |
| `postgres` không khoẻ | `docker compose logs postgres`, `df -h`. Đĩa đầy là nguyên nhân hay gặp |
| Mọi thứ khoẻ, nhưng bên ngoài không vào được | `docker compose restart cloudflared`, xem log của nó |
| SSH cũng không vào được | Trang quản trị VPS → khởi động lại. Quá 15 phút thì sang [D.6](#d6-khôi-phục-dữ-liệu) |

Sập quá 30 phút: SePay đã ngừng gửi lại webhook. Worker khởi động lại thì tự quét 48 giờ gần nhất. Worker không khởi động lại thì tự quét tới lượt gần nhất chạy trọn. Muốn quét ngay, hoặc xa hơn 48 giờ thì tăng `hours`:

```bash
docker compose exec worker python -c "
import asyncio; from app.payments.router import sweep_transfers
print(asyncio.run(sweep_transfers(hours=48)), 'transfers recorded')"
```

### D.2 Worker ngừng chạy

Hậu quả tăng dần: vé không được phát, đơn quá hạn không được đối soát nên ghế của chúng không được nhả. Ghế mới giữ mà chưa thanh toán vẫn bán lại được, và tiền vẫn được webhook ghi nhận bình thường.

1. `docker compose logs --tail 100 worker`, rồi `docker compose restart worker`.
2. Xem tồn đọng: `SELECT event_type, count(*), min(created_at) FROM outbox WHERE processed_at IS NULL GROUP BY 1`.
3. Worker tự làm bù khi chạy lại. Không cần sửa dữ liệu.
4. Ngừng quá 48 giờ thì chạy lệnh quét ở D.1 với số giờ lớn hơn.

### D.3 Hệ thống chậm trong lúc bán

1. **Giảm số người được vào trước, tìm nguyên nhân sau.** Đã có [8.5](#85-hàng-chờ-chỉnh-được-trong-lúc-bán) thì dùng `PUT /admin/shows/{id}/queue`. Chưa có thì giảm `QUEUE_ADMIT_PER_SECOND` trong `.env.app`, rồi thay lần lượt từng bản: `for s in api_a api_b api_c api_d; do docker compose up -d --no-deps --wait $s; done`.
2. Xem câu query đang chạy lâu:

```sql
SELECT pid, now() - query_start AS running, wait_event_type, left(query, 80)
FROM pg_stat_activity WHERE state <> 'idle' ORDER BY running DESC LIMIT 10;
```

3. CPU của API đầy mà Postgres rảnh: thêm container API. Postgres đầy: giảm tiếp số người được vào.
4. **Không** tăng `DB_POOL_SIZE` trong lúc bán. Nó thường làm Postgres chậm thêm.

### D.4 Khách không nhận được email

1. Trấn an khách: vé luôn có trong mục "Vé của tôi".
2. `GET /admin/orders?email=...`: đơn có `PAID` và có vé không?
3. `GET /admin/outbox`: đọc `last_error`. Danh sách này chỉ có email mà worker đã bỏ cuộc, sau 15 lần hỏng trong khoảng 4 giờ. Mới hỏng thì xem Sentry, hoặc `docker compose logs --since 1h worker | grep SMTP`.

| `last_error` | Làm gì |
| --- | --- |
| Có chữ `quota` hoặc 429 | Nâng gói Resend |
| `Authentication` | API key bị thu hồi hoặc sai. Tạo key mới, sửa `SMTP_PASSWORD` ([4.9](#49-xoay-khoá)) |
| Không có lỗi, đã gửi | Xem trong Resend. Khách kiểm tra thư rác. `email_undeliverable` thì nhờ khách đổi email |

4. Sửa xong thì email tự gửi bù. Mỗi lần hỏng, worker chờ gấp đôi rồi mới thử lại, nên email cuối cùng đi muộn nhất là sau một khoảng bằng thời gian đã hỏng, và không quá một giờ. Email nào worker đã bỏ cuộc mới cần `POST /admin/outbox/{id}/retry`.

### D.5 Dữ liệu bán vé sai

Nghiêm trọng nhất. **Dừng bán trước.** Lệnh này chặn mọi lượt giữ mới của show; đơn đang trả tiền vẫn hoàn tất. Ghi lại giá trị cũ để mở bán lại:

```sql
SELECT id, sale_starts_at FROM shows WHERE id = '<show>';
UPDATE shows SET sale_starts_at = starts_at - interval '1 minute' WHERE id = '<show>';
```

1. Chạy [`check.sql`](#c8-kiểm-tra-dữ-liệu), ghi lại dòng nào khác 0.
2. Sao lưu ngay: `docker compose exec -T -u postgres postgres pgbackrest --stanza=main --type=diff backup`.
3. **Không sửa dữ liệu** khi chưa hiểu nguyên nhân. Chép các dòng liên quan ra file.
4. Hai người cùng một ghế: người có `paid_at` sớm hơn được giữ. Gọi điện cho người còn lại, hoàn tiền và mời đổi sang ghế tốt hơn.
5. Viết test tái hiện được lỗi rồi mới mở bán lại.

### D.6 Khôi phục dữ liệu

1. Chọn thời điểm **ngay trước** sự cố. Ghi lại theo giờ UTC.
2. Làm theo lệnh khôi phục ở [4.8](#48-sao-lưu-và-khôi-phục). Giữ volume dự phòng.
3. Trước khi mở lại cho khách, chạy lệnh quét 48 giờ ở D.1. Tiền khách đã chuyển trong khoảng dữ liệu bị mất sẽ được ghi nhận lại từ SePay. Giao dịch của những đơn đã mất sẽ thành `UNMATCHED`.
4. Với mỗi `UNMATCHED`, nội dung chuyển khoản vẫn có mã `EVH...`. Liên hệ khách để tạo lại đơn hoặc hoàn tiền.
5. Chạy `check.sql`.
6. Redis giữ dữ liệu mới hơn Postgres. Nếu đang trong đợt bán, xoá các khoá `queue:<show>:*` và báo khách vào lại hàng.

### D.7 Webhook SePay bị từ chối

1. SePay → nhật ký webhook: mã lỗi là gì?

| Mã | Nguyên nhân |
| --- | --- |
| 401 | Sai `SEPAY_WEBHOOK_SECRET`, hoặc đồng hồ máy chủ lệch quá 5 phút: `timedatectl` |
| 403 | Cloudflare chặn. Xem Security → Events, kiểm tra Bot Fight Mode đã tắt |
| 5xx, hết giờ | Xem [D.1](#d1-api-không-trả-lời) |
| Không có lần gửi nào | Webhook bị tắt trên SePay, hoặc chính SePay hỏng: xem mục 5 |

2. Đối soát đang bù cho các đơn còn chờ. Khách nhận vé chậm hơn, nhiều nhất khoảng 6 phút.
3. Sửa xong, bấm gửi lại trên SePay, rồi chạy lệnh quét ở [D.1](#d1-api-không-trả-lời). Hỏng quá 48 giờ thì tăng `hours` cho đủ: worker khởi động lại chỉ tự quét 48 giờ gần nhất, và mỗi lần deploy là một lần khởi động lại.
4. Cảnh báo `The messages of SePay do not arrive` tự hết khi có một giao dịch mới do webhook báo. Webhook tới muộn hơn lượt đối soát, ba lần liền, cũng làm nó kêu: giao dịch đã ghi từ danh sách thì giữ nguyên, webhook tới sau không đổi gì.
5. SePay hỏng cả webhook lẫn API (Sentry: `could not check SePay`, `sweep_transfers failed`): khách trả tiền rồi mà đơn vẫn hết hạn sau 12 phút, và ghế được bán lại. Đang bán đông thì dừng bán ([D.5](#d5-dữ-liệu-bán-vé-sai)), để khỏi phải hoàn tiền bằng tay. SePay chạy lại thì không phải làm gì: trong 10 phút, worker tự ghi nhận mọi khoản tiền.

### D.8 Redis hỏng hoặc đầy

1. Show **không** bật hàng chờ vẫn bán bình thường. Show bật hàng chờ thì dừng.
2. `docker compose restart redis`. Hàng chờ còn nguyên nhờ `appendonly`.
3. Đầy bộ nhớ: `docker compose exec redis redis-cli info memory`. Tăng `--maxmemory` trong compose rồi khởi động lại. **Đừng** đổi `noeviction`.
4. Không cứu được dữ liệu và đang giữa đợt bán: khởi động lại với volume mới. Mọi người vào lại hàng và nhận số mới. Không ghế nào bị bán trùng. Thông báo cho khách.

### D.9 "Tôi chuyển tiền rồi mà chưa có vé"

1. Xin mã `EVH...` hoặc email. `GET /admin/orders?reference=...`

| Trạng thái đơn | Trả lời và xử lý |
| --- | --- |
| `PAID`, có vé | Vé nằm trong "Vé của tôi". Gọi `resend-tickets` |
| `PAID`, chưa có vé | Worker chậm. Xem [D.2](#d2-worker-ngừng-chạy) |
| `PENDING`, `amount_received` nhỏ hơn `total` | Còn thiếu. Nhờ khách chuyển nốt, cùng nội dung |
| `PENDING`, chưa nhận gì | Ngân hàng chậm, hoặc webhook lỗi. Chờ đối soát, tối đa khoảng 12 phút |
| `NEEDS_REFUND`, `NEEDS_REVIEW` | Giải thích lý do, xin tài khoản nhận hoàn tiền |
| `PAID`, khách xin huỷ và bạn đồng ý | `POST /admin/orders/{id}/cancel`, chuyển khoản lại, rồi `refund`. Ghế mở bán lại ngay |
| `EXPIRED`, chưa nhận gì | Tìm trong `GET /admin/payments`: có giao dịch `UNMATCHED` cùng số tiền không? Có thì `apply` vào đơn |
| `EXPIRED`, và SePay đang hỏng hoặc vừa hỏng | Chờ SePay chạy lại, thêm 10 phút. Ghế còn trống thì khách tự có vé, ghế đã bán thì đơn thành `NEEDS_REFUND` ([D.7](#d7-webhook-sepay-bị-từ-chối)) |

2. Không tìm thấy ở đâu: xin ảnh chụp giao dịch, so **số tài khoản nhận**. Khách có thể đã chuyển nhầm nơi khác.

### D.10 Nghi bị xâm nhập

1. Chưa vội tắt máy. Chụp snapshot của VPS trong trang quản trị để giữ chứng cứ.
2. Đổi ngay `JWT_SECRET` (mọi người bị đăng xuất), token SePay, R2, Resend và khoá SSH.
3. `SELECT * FROM admin_actions ORDER BY created_at DESC LIMIT 50`. Kiểm tra mọi user có role `admin`.
4. Dựng lại trên VPS mới từ bản sao lưu. Không dùng lại máy cũ.
5. Lộ dữ liệu cá nhân thì có nghĩa vụ thông báo. Gọi luật sư trong ngày; một số loại dữ liệu có hạn 72 giờ.

### D.11 Trang web không mở được

API vẫn chạy, nên không có cảnh báo từ bên ngoài. Vé đã mua vẫn nằm trong email của khách.

1. `docker compose ps web_a web_b`. Không thấy hai container này: chạy lại lượt deploy của chính bản đang chạy ([4.6](#46-deploy-tự-động-và-quay-lui), phần quay lui).
2. Có mà không khoẻ: `docker compose logs --tail 50 web_a`, rồi `docker compose up -d --no-deps --force-recreate web_a web_b`.
3. Cả hai đều khoẻ: hỏi thẳng nginx bằng `docker compose exec nginx curl -sI localhost`. Được 200 ở đây mà khách vẫn không vào được thì lỗi ở Cloudflare: xem luật chặn và cấu hình Tunnel.

## Phụ lục E: Những thứ cố ý không làm

| Không làm | Vì sao | Xem lại khi |
| --- | --- | --- |
| Microservices, Kafka, RabbitMQ | Outbox cộng worker đủ dùng. Đã đo: có vé sau 2 giây | Có nhiều đội cùng làm |
| Kubernetes | Docker Compose thay từng bản đã không rớt request | Quá 5 máy app |
| Chia nhỏ Postgres theo show | Postgres dùng 12% một nhân ở mốc 1.000 người | Trên 300.000 người |
| WebSocket cho sơ đồ ghế | 20 KB mỗi 2 giây qua CDN là đủ ([6.4](#64-tách-trạng-thái-ghế-khỏi-sơ-đồ-ghế)) | Khách phàn nàn chọn ghế bị giật |
| Bảng refresh token | `tokens_valid_after` thu hồi được ngay mà không thêm bảng ([3.5](#35-phiên-đăng-nhập-dài-và-thu-hồi-được)) | Cần đăng xuất từng thiết bị riêng |
| Mã QR đổi theo thời gian (#153) | Ai quét trước vào trước. Cần ứng dụng riêng | Có nạn vé giả thật |
| Soát vé khi mất mạng (#155) | Danh sách in giấy và 4G dự phòng đủ cho sự kiện nhỏ | Sự kiện trên 5.000 khách |
| Xác minh số điện thoại (#84) | Tốn phí SMS cho mỗi người. Email và CAPTCHA chặn được phần lớn | Phát hiện phe vé mua số lượng lớn |
| Hoàn tiền tự động (#136) | SePay chỉ đọc tiền vào, không chuyển tiền ra | Đổi sang cổng thanh toán có API hoàn tiền |
| Nhiều cổng thanh toán | Một cổng đã có đối soát là đủ để bắt đầu | Khách nước ngoài cần trả bằng thẻ |
| Elasticsearch | Vài trăm show thì Postgres tìm tốt | Trên 10.000 sự kiện |
| Bản dịch thông báo lỗi của API | Frontend dịch theo `code`, vốn cố định | Có bên thứ ba dùng API trực tiếp |

## Phụ lục F: Nguồn và mức độ kiểm chứng

### Đã chạy thật ngày 13/12/2026

Trong một bản clone tạm, trên MacBook M4 Pro, Docker 29.1:

- Toàn bộ sửa đổi của giai đoạn 1 (trừ 1.12 và `GET /admin/actions` ở 1.8), cùng 3.5 (trừ thời hạn token riêng cho nhân viên), 3.7, phần CORS của 3.10, phần header của 4.5, 5.1, 5.2 và 6.3: **105 test đạt**, gồm 77 test có sẵn, trong đó vài test được sửa theo giao diện mới. `alembic check` không lệch.
- Các test mới về mailer, worker, đăng nhập, dữ liệu xấu, quá tải, health và khoá sự kiện đã được chạy riêng trên code gốc, và trượt đúng như mong muốn.
- Image Docker, nginx, hai bản API, worker, Postgres, Redis chạy cùng nhau. Thay từng bản dưới tải; bản hỏng tự quay lui. `deploy.sh` chạy qua SSH thật với `compose.prod.yml`, sáu tình huống ở [4.6](#46-deploy-tự-động-và-quay-lui) (19/12/2026). Workflow deploy vào staging từ GitHub, năm lần (24/12/2026).
- k6: 100 và 1.000 khách trọn luồng; 6.000 và 14.000 lượt poll mỗi giây.
- pgBackRest 2.60.1: sao lưu và khôi phục theo thời điểm, với một máy chủ tương thích S3 cục bộ.
- PgBouncer 1.26.1 chế độ `transaction`: cả bộ test đạt, không sửa app.
- User Postgres chỉ có quyền đọc ghi dữ liệu: đi được trọn luồng mua vé. User hiện tại thì chạy được lệnh shell trên máy chủ DB.
- Sentry SDK 3.0.2, thuật toán VietQR với chuỗi mẫu của NAPAS, chữ ký Svix với dữ liệu mẫu của họ, ba khoá thử của Turnstile, boto3 với máy chủ tương thích S3.
- Kiểm tra cú pháp: `actionlint`, `shellcheck`, `nginx -t`, `alloy validate`, `docker compose config`.

### Chưa kiểm chứng, phải thử ở staging

- Mã tham chiếu ngân hàng có giống nhau giữa webhook và API của SePay hay không. **Quan trọng nhất**, xem [7.1](#71-kiểm-chứng-sepay-bằng-tiền-thật).
- Alloy gửi số liệu và log thật lên Grafana Cloud ([5.4](#54-số-liệu-và-bảng-theo-dõi)).
- Mọi bước không có ký hiệu 🧪.

### Nguồn

| Chủ đề | Trang đã đọc |
| --- | --- |
| SePay | [API v2](https://developer.sepay.vn/vi/sepay-api/v2/giao-dich/danh-sach), [API v1](https://developer.sepay.vn/vi/sepay-api/api-giao-dich), [chữ ký webhook](https://developer.sepay.vn/en/sepay-webhooks/xac-thuc), [gửi lại khi lỗi](https://developer.sepay.vn/en/sepay-webhooks/xu-ly-loi), [đối soát](https://developer.sepay.vn/en/sepay-webhooks/doi-soat-giao-dich), [bảng giá](https://sepay.vn/bang-gia.html) |
| Cloudflare cache | [Cache-Control](https://developers.cloudflare.com/cache/concepts/cache-control/), [mặc định](https://developers.cloudflare.com/cache/concepts/default-cache-behavior/), [Cache Rules](https://developers.cloudflare.com/cache/how-to/cache-rules/settings/), [thời hạn tối thiểu](https://developers.cloudflare.com/cache/how-to/edge-browser-cache-ttl/) |
| Cloudflare khác | [Tunnel](https://developers.cloudflare.com/tunnel/), [bản sao của Tunnel](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/tunnel-availability/), [header tới máy chủ](https://developers.cloudflare.com/fundamentals/reference/http-headers/), [WAF](https://developers.cloudflare.com/waf/custom-rules/), [giới hạn tần suất](https://developers.cloudflare.com/waf/rate-limiting-rules/), [Bot Fight Mode](https://developers.cloudflare.com/bots/get-started/bot-fight-mode/), [giá Zero Trust](https://www.cloudflare.com/plans/sase-zero-trust.md) |
| R2 | [boto3](https://developers.cloudflare.com/r2/examples/aws/boto3/), [bucket công khai](https://developers.cloudflare.com/r2/buckets/public-buckets/), [giá](https://developers.cloudflare.com/r2/pricing/), [Bucket Lock](https://developers.cloudflare.com/r2/buckets/bucket-locks/) |
| Turnstile | [kiểm tra ở máy chủ](https://developers.cloudflare.com/turnstile/get-started/server-side-validation/), [khoá thử](https://developers.cloudflare.com/turnstile/troubleshooting/testing/) |
| Resend, Svix | [SMTP](https://resend.com/docs/send-with-smtp), [giới hạn](https://resend.com/docs/knowledge-base/account-quotas-and-limits), [chống gửi trùng](https://resend.com/docs/dashboard/emails/idempotency-keys), [vùng gửi](https://resend.com/docs/dashboard/domains/regions), [chữ ký Svix](https://docs.svix.com/receiving/verifying-payloads/how-manual) |
| CI, Docker | [uv trong Docker](https://docs.astral.sh/uv/guides/integration/docker/), [uv trong Actions](https://docs.astral.sh/uv/guides/integration/github/), [GitHub Environments](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments), [vụ tấn công trivy-action](https://github.com/aquasecurity/trivy/security/advisories/GHSA-69fq-xp46-6x23) |
| nginx, PgBouncer, pgBackRest | [upstream](https://nginx.org/en/docs/http/ngx_http_upstream_module.html), [PgBouncer](https://www.pgbouncer.org/features.html), [pgBackRest](https://pgbackrest.org/news.html) |
| Giám sát | [Sentry FastAPI](https://docs.sentry.io/platforms/python/integrations/fastapi/), [dữ liệu Sentry gửi đi](https://docs.sentry.io/platforms/python/data-management/data-collected/), [giá Sentry](https://sentry.io/pricing/), [giá Grafana Cloud](https://grafana.com/pricing/) |
| VPS | [DigitalOcean](https://www.digitalocean.com/pricing/droplets), [Hetzner](https://www.hetzner.com/cloud/regular-performance/) |
| Pháp lý (phân tích và tin tức; văn bản gốc chỉ đọc được một phần nghị định) | [Nghị định 356/2025, luatvietnam.vn](https://luatvietnam.vn/dan-su/nghi-dinh-356-2025-nd-cp-quy-dinh-chi-tiet-luat-bao-ve-du-lieu-ca-nhan-422896-d1.html), [EY về Nghị định 356](https://www.ey.com/vi_vn/technical/tax/tax-and-law-updates/nghi-dinh-so-356-2025-nd-cp-quy-dinh-chi-tiet-mot-so-dieu-va-bien-phap-thi-hanh-luat-bao-ve-du-lieu-ca-nhan), [Luật Thương mại điện tử, thanhtra.com.vn](https://thanhtra.com.vn/doanh-nghiep-70CE54C31/luat-thuong-mai-dien-tu-hieu-luc-tu-172026-co-gi-moi-fd5a097f0.html), [baodauthau.vn](https://baodauthau.vn/8-noi-dung-moi-noi-bat-cua-luat-thuong-mai-dien-tu-post191869.html) |

Giá cả, giới hạn gói miễn phí và phiên bản phần mềm thay đổi thường xuyên. Trước khi làm mỗi bước, mở lại trang nguồn tương ứng.
