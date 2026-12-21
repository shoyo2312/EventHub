# Poster lên object storage — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Poster được ghi vào object storage qua S3 API: MinIO ở dev và test, Cloudflare R2 ở production. Bỏ hẳn thư mục `uploads/`.

**Architecture:** File mới `app/storage.py` bọc một client `boto3` dùng chung cho cả process, có hai hàm `save_public` và `delete_public`. `upload_poster` trả kết nối DB trước khi đẩy ảnh, kiểm tra lại trạng thái ngay trong lệnh `UPDATE`, rồi xoá poster cũ sau khi commit. `docker-compose.yml` chạy MinIO và một container chạy một lần để tạo bucket.

**Tech Stack:** FastAPI, SQLAlchemy async, boto3, MinIO (image Chainguard), pytest.

**Spec:** `docs/superpowers/specs/2026-12-16-poster-object-storage-design.md`

## Global Constraints

- **Repo đang có thay đổi chưa commit từ một phiên khác** ở `app/catalog/router.py`, `app/config.py`, `docs/api.md`, `tests/test_auth.py`, `tests/test_admin.py` và vài file khác. Làm tiếp trên đó, không được revert. Khi commit chỉ stage phần của mình (`git add -p`), hoặc đợi phần kia được commit trước.
- Commit trên nhánh `dev`, dùng tiền tố `feat:`, `test:`, `docs:`, `chore:`. **Không** thêm dòng `Co-Authored-By`.
- Không có đường ghi đĩa local dự phòng. Thiếu cấu hình S3 ở dev thì upload trả 503.
- Image ghim theo digest:
  - `cgr.dev/chainguard/minio@sha256:28f164c066f5ed71e8735361910308da83c38782dd239e9a1218f515063a4f9c`
  - `cgr.dev/chainguard/minio-client:latest-dev@sha256:cc80d38b740d9360db207fea5f07d138f91f18e7c145c82674e7cd75efe49cdb`. Phải là bản `-dev` vì bản thường không có `sh`.
- Thông tin MinIO ở dev:
  - User `eventhub`, mật khẩu `eventhub-dev-secret`.
  - Bucket `eventhub-media` cho dev, `eventhub-media-test` cho test. Cả hai cho đọc ẩn danh.
- Client boto3:
  - `region_name="auto"` (đã thử, MinIO nhận).
  - `Config(connect_timeout=5, read_timeout=15, retries={"max_attempts": 3})`.
- `put_object` gửi `ContentType` và `CacheControl="public, max-age=31536000, immutable"`.
- Key là `posters/{event_id}-{uuid4().hex}.{ext}`. Content type: `jpg` → `image/jpeg`, `png` → `image/png`, `webp` → `image/webp`.
- Storage lỗi (`botocore.exceptions.BotoCoreError` hoặc `ClientError`) thì trả `AppError(503, "SERVICE_UNAVAILABLE", "Poster storage is unavailable. Please try again.")`.
- Ruff, độ dài dòng tối đa 100: `uv run ruff check .` phải sạch.

## Review Focus

1. **Máy dev chưa bật MinIO.** Upload phải trả 503, không được ra 500. Test `test_storage_down_is_503` ở Task 1 giữ điều này.
2. **Chạy lại `docker compose up` trên máy đã có bucket.** `minio-init` vẫn phải thoát với mã 0. Bước kiểm tra ở Task 1 chạy nó hai lần.
3. **DB dev còn poster cũ dạng `http://localhost:8000/uploads/...`.** Thay poster không được lỗi; URL lạ bị bỏ qua. Test `test_delete_ignores_urls_it_did_not_store` ở Task 1 giữ điều này.
4. **Xoá poster cũ thất bại sau khi đã commit.** API vẫn trả 200 và chỉ ghi log. Test `test_delete_failure_is_logged_not_raised` ở Task 1 giữ điều này.
5. **Hai lần upload cùng lúc cho một sự kiện.** Một object sẽ bị bỏ lại trong bucket. Chấp nhận được, chỉ ghi chú bằng một comment `ponytail:` ở Task 2, không viết test.

---

### Task 1: MinIO ở dev và `app/storage.py`

**Files:**
- Modify: `docker-compose.yml` (thêm `minio`, `minio-init`, volume `minio-data`)
- Modify: `.env.example`, `pyproject.toml`, `uv.lock` (`uv add boto3`)
- Modify: `app/config.py` (thêm 5 setting, thêm vào danh sách bắt buộc ở production)
- Create: `app/storage.py`
- Modify: `tests/conftest.py` (biến môi trường S3 cho test)
- Modify: `tests/test_auth.py::test_production_requires_real_settings`
- Create: `tests/test_storage.py`

**Interfaces:**
- Produces:
  - `settings.s3_endpoint_url`, `s3_access_key_id`, `s3_secret_access_key`, `s3_bucket`, `media_base_url`. Tất cả kiểu `str`, mặc định `""`. `media_base_url` không có `/` ở cuối.
  - `app.storage._s3`: client boto3 tạo khi import, test sẽ monkeypatch.
  - `async def save_public(key: str, data: bytes, content_type: str) -> str`: trả `f"{settings.media_base_url}/{key}"`.
  - `async def delete_public(url: str | None) -> None`: không làm gì nếu `url` là `None` hoặc không bắt đầu bằng `f"{settings.media_base_url}/"`. Lỗi thì `log.warning`, không ném ra.

- [ ] **Step 1: Thêm MinIO vào `docker-compose.yml`**

Thêm vào `services:` và thêm `minio-data:` vào `volumes:`:

```yaml
  minio:
    image: cgr.dev/chainguard/minio@sha256:28f164c066f5ed71e8735361910308da83c38782dd239e9a1218f515063a4f9c
    command: [server, /data, --console-address, ":9001"]
    environment:
      MINIO_ROOT_USER: eventhub
      MINIO_ROOT_PASSWORD: eventhub-dev-secret
    ports:
      - "9000:9000"
      - "9001:9001"
    volumes:
      - minio-data:/data
    healthcheck:
      # The image has bash but no curl, wget or grep.
      test:
        - CMD
        - bash
        - -c
        - >-
          exec 3<>/dev/tcp/127.0.0.1/9000 &&
          printf 'GET /minio/health/ready HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n' >&3 &&
          read -r line <&3 && [[ $$line == *' 200 '* ]]
      interval: 5s
      timeout: 3s
      retries: 10

  # Creates the dev and test buckets, readable by anyone like the R2 bucket behind media.<domain>.
  minio-init:
    image: cgr.dev/chainguard/minio-client:latest-dev@sha256:cc80d38b740d9360db207fea5f07d138f91f18e7c145c82674e7cd75efe49cdb
    depends_on:
      minio:
        condition: service_healthy
    environment:
      MC_HOST_local: http://eventhub:eventhub-dev-secret@minio:9000
    entrypoint: [sh, -c]
    command:
      - >-
        mc mb --ignore-existing local/eventhub-media local/eventhub-media-test &&
        mc anonymous set download local/eventhub-media &&
        mc anonymous set download local/eventhub-media-test
```

- [ ] **Step 2: Kiểm tra MinIO chạy và `minio-init` chạy lại được**

Run:
```bash
docker compose up -d minio && docker compose run --rm minio-init && docker compose run --rm minio-init
docker compose ps minio
```
Kết quả đúng:
- Cả hai lần `minio-init` đều thoát với mã 0.
- `minio` hiện `healthy`.
- `curl -s -o /dev/null -w '%{http_code}' http://localhost:9000/eventhub-media/nope` in ra `404` (bucket công khai, không có object), không phải `403`.

- [ ] **Step 3: Cài boto3**

Run: `uv add boto3`
Kết quả đúng: `pyproject.toml` có thêm `boto3` trong `dependencies` và `uv.lock` được cập nhật.

- [ ] **Step 4: Cấu hình**

`app/config.py`:
- Thêm năm setting ở trên ngay dưới `upload_dir`, kèm comment: `# Posters: S3 API. MinIO from docker-compose.yml in dev, Cloudflare R2 in production.`
- Thêm năm tên đó vào tuple `required` trong `_production_needs_real_settings`.
- **Chưa** xoá `upload_dir`. Task 2 làm việc đó.

`.env.example`: thêm khối sau dưới `UPLOAD_DIR` và thêm `S3_*` cùng `MEDIA_BASE_URL` vào comment ở dòng 1, chỗ liệt kê các biến production bắt buộc.

```
# Posters. Dev: MinIO from docker-compose (console http://localhost:9001, same user and password).
# Production: R2, S3_ENDPOINT_URL=https://<ACCOUNT_ID>.r2.cloudflarestorage.com and
# MEDIA_BASE_URL=https://media.<domain>, with a token limited to this one bucket.
S3_ENDPOINT_URL=http://localhost:9000
S3_ACCESS_KEY_ID=eventhub
S3_SECRET_ACCESS_KEY=eventhub-dev-secret
S3_BUCKET=eventhub-media
MEDIA_BASE_URL=http://localhost:9000/eventhub-media
```

`tests/conftest.py`: thêm vào khối `os.environ` (trước mọi import của app):

```python
# The test bucket in MinIO from docker-compose.yml; minio-init creates it, readable by anyone.
_s3 = os.environ.get("TEST_S3_ENDPOINT_URL", "http://localhost:9000")
os.environ["S3_ENDPOINT_URL"] = _s3
os.environ["S3_ACCESS_KEY_ID"] = "eventhub"
os.environ["S3_SECRET_ACCESS_KEY"] = "eventhub-dev-secret"
os.environ["S3_BUCKET"] = "eventhub-media-test"
os.environ["MEDIA_BASE_URL"] = f"{_s3}/eventhub-media-test"
```

- [ ] **Step 5: Viết test thất bại trước**

`tests/test_auth.py::test_production_requires_real_settings`: thêm vào dict `real`:

```python
        "s3_endpoint_url": "https://acc.r2.cloudflarestorage.com",
        "s3_access_key_id": "k",
        "s3_secret_access_key": "s",
        "s3_bucket": "eventhub-media",
        "media_base_url": "https://media.eventhub.example",
```

`tests/test_storage.py` (file mới). Dùng `httpx.AsyncClient()` để GET URL công khai. Mỗi test dùng key có `uuid4().hex` để không đụng nhau. Fake client là một class nhỏ có `put_object` / `delete_object` ném `EndpointConnectionError(endpoint_url="http://down")` hoặc ghi lại các lần gọi.

```python
async def test_saved_file_is_public_and_cached_for_a_year():
    url = await save_public(key, PNG, "image/png")
    assert url == f"{settings.media_base_url}/{key}"
    r = await http.get(url)
    assert r.status_code == 200 and r.content == PNG
    assert r.headers["content-type"] == "image/png"
    assert r.headers["cache-control"] == "public, max-age=31536000, immutable"

async def test_delete_removes_the_file():
    url = await save_public(key, PNG, "image/png")
    await delete_public(url)
    assert (await http.get(url)).status_code == 404

async def test_delete_ignores_urls_it_did_not_store(monkeypatch):
    monkeypatch.setattr(storage, "_s3", recording_fake)
    await delete_public(None)
    await delete_public("http://localhost:8000/uploads/posters/old.png")
    assert recording_fake.calls == []

async def test_delete_failure_is_logged_not_raised(monkeypatch, caplog):
    monkeypatch.setattr(storage, "_s3", failing_fake)
    await delete_public(f"{settings.media_base_url}/posters/x.png")
    assert "posters/x.png" in caplog.text

async def test_storage_down_is_503(monkeypatch):
    monkeypatch.setattr(storage, "_s3", failing_fake)
    with pytest.raises(AppError) as e:
        await save_public("posters/x.png", PNG, "image/png")
    assert (e.value.status, e.value.code) == (503, "SERVICE_UNAVAILABLE")
```

- [ ] **Step 6: Chạy test, xác nhận thất bại**

Run: `uv run pytest tests/test_storage.py tests/test_auth.py::test_production_requires_real_settings -q`
Kết quả đúng: FAIL. `test_storage.py` lỗi `ModuleNotFoundError: app.storage`. Test settings thất bại vì `S3_ENDPOINT_URL` chưa bắt buộc.

- [ ] **Step 7: Viết `app/storage.py`**

- Docstring của module nói rõ: S3 API, MinIO ở dev, R2 ở production.
- `_s3 = boto3.client("s3", endpoint_url=settings.s3_endpoint_url or None, ...)`, dùng region và `Config` ở Global Constraints.
- Cả hai hàm gọi boto3 qua `fastapi.concurrency.run_in_threadpool`.
- Key lấy từ URL bằng `url.removeprefix(f"{settings.media_base_url}/")`.
- Log dùng `logging.getLogger(__name__)`.

- [ ] **Step 8: Chạy test, xác nhận đạt**

Run: `uv run pytest tests/test_storage.py tests/test_auth.py -q && uv run ruff check .`
Kết quả đúng: tất cả PASS, ruff không báo gì.

- [ ] **Step 9: Commit**

```bash
git add docker-compose.yml .env.example pyproject.toml uv.lock app/storage.py tests/test_storage.py
git add -p app/config.py tests/conftest.py tests/test_auth.py   # only this task's hunks
git commit -m "feat: add S3 poster storage with MinIO in docker-compose for dev and tests"
```

---

### Task 2: `upload_poster` ghi lên storage, bỏ `uploads/`

**Files:**
- Modify: `app/catalog/router.py`: hàm `upload_poster` (khoảng dòng 478–511) và phần import (`Path`, `run_in_threadpool` không còn dùng thì bỏ)
- Modify: `app/main.py`: bỏ dòng 2 (`Path`), dòng 5 (`StaticFiles`), dòng 43–44 (`mkdir` và `mount`)
- Modify: `app/config.py`: bỏ `upload_dir`, sửa comment của `public_base_url` thành `# Used to build password reset links.`
- Modify: `.env.example`: bỏ `UPLOAD_DIR=uploads`
- Modify: `tests/conftest.py`: bỏ dòng `UPLOAD_DIR` và `import tempfile`
- Test: `tests/test_catalog.py`, `tests/test_admin.py`

**Interfaces:**
- Consumes: `save_public`, `delete_public` từ Task 1. Import bằng `from app.storage import delete_public, save_public`, để test patch được `catalog.save_public`.

- [ ] **Step 1: Viết test thất bại trước**

`tests/test_catalog.py::test_poster_upload_checks_content_and_size`: ngay sau `assert r.status_code == 200`, thêm:

```python
    url = r.json()["poster_url"]
    assert url.startswith(f"{settings.media_base_url}/posters/{event_id}-")
    got = await http.get(url)
    assert got.status_code == 200 and got.content == png
    assert got.headers["content-type"] == "image/png"
```

Hai test mới trong `tests/test_catalog.py`:

```python
async def test_new_poster_replaces_and_deletes_the_old_one(client, make_user):
    # upload png -> old_url; upload jpg (b"\xff\xd8\xff" + zeros) -> new_url
    assert (await http.get(old_url)).status_code == 404
    got = await http.get(new_url)
    assert got.status_code == 200 and got.headers["content-type"] == "image/jpeg"
    # GET /events/{id} as the organizer
    assert event["poster_url"] == new_url

async def test_poster_storage_down_keeps_the_old_poster(client, make_user, monkeypatch):
    # upload png -> old_url; then monkeypatch storage._s3 with a fake whose put_object raises
    # EndpointConnectionError
    assert r.status_code == 503 and r.json()["error"]["code"] == "SERVICE_UNAVAILABLE"
    assert event["poster_url"] == old_url and event["status"] == "DRAFT"
```

`tests/test_admin.py::test_poster_uploaded_while_the_event_is_submitted_is_refused`:
- Đổi `catalog.run_in_threadpool` thành `catalog.save_public`.
- Wrapper `paused(key, data, content_type)` ghi lại URL mà hàm thật trả về vào `stored`.
- Thêm ở cuối: `assert (await http.get(stored[0])).status_code == 404  # the file it stored is deleted`.

- [ ] **Step 2: Chạy test, xác nhận thất bại**

Run: `uv run pytest tests/test_catalog.py tests/test_admin.py -q -k poster`
Kết quả đúng: FAIL, vì URL vẫn là `.../uploads/posters/...` và `catalog.save_public` chưa có.

- [ ] **Step 3: Viết lại `upload_poster` theo đúng thứ tự này**

1. `_owned_event` (không khoá) rồi kiểm tra `EDITABLE`, như hiện nay. Lưu `old_url = event.poster_url`, rồi `await session.commit()` để trả kết nối trước khi gọi mạng. Session dùng `expire_on_commit=False`.
2. Đọc file, kiểm tra dung lượng và loại ảnh, như hiện nay.
3. `url = await save_public(key, data, content_type)`. Lỗi 503 tự đi ra ngoài.
4. Giữ nguyên lệnh `UPDATE ... WHERE status IN EDITABLE RETURNING id` đang có. Nếu không trả dòng nào: `await delete_public(url)` rồi ném `invalid_state(...)` như hiện nay.
5. `await session.commit()`, rồi `await delete_public(old_url)`, rồi trả `{"poster_url": url}`.

- Thay comment `ponytail:` cũ bằng: `# ponytail: two uploads at once for one event leave one file behind; lock the row if it matters.`
- Sửa comment phía trên `UPDATE` cho khớp: không giữ khoá cũng không giữ kết nối trong lúc đẩy ảnh.

Sau đó làm phần dọn trong `app/main.py`, `app/config.py`, `.env.example` và `tests/conftest.py` như mục Files.

- [ ] **Step 4: Chạy toàn bộ test, xác nhận đạt**

Run: `uv run pytest -q && uv run ruff check . && grep -rn "upload_dir\|UPLOAD_DIR\|/uploads" app tests .env.example`
Kết quả đúng: tất cả PASS, ruff không báo gì, `grep` không in ra dòng nào.

- [ ] **Step 5: Commit**

```bash
git add -p app/catalog/router.py app/main.py app/config.py .env.example tests/conftest.py tests/test_catalog.py tests/test_admin.py
git commit -m "feat: store posters in object storage and delete the replaced one"
```

---

### Task 3: Tài liệu

**Files:**
- Modify: `docs/roadmap.md`, `docs/scenarios.md`, `docs/api.md`

- [ ] **Step 1: Sửa `docs/roadmap.md`**

| Chỗ | Đổi thành |
| --- | --- |
| Dòng 279, cột Dev của hàng "Ảnh" | `MinIO trong docker-compose.yml, localhost:9000/eventhub-media` |
| Bước 3.1, mục "Cần có" | Thêm: dev và test dùng MinIO có sẵn trong `docker-compose.yml`, không cần tài khoản Cloudflare. Ghi rằng `boto3` đã được cài |
| Bước 3.1, code block `boto3.client(...)` | `endpoint_url=settings.s3_endpoint_url`, key lấy từ `settings.s3_*` |
| Bước 3.1, mục 2 (dòng 859) | Dev và test chạy MinIO, không còn ghi đĩa và không còn `StaticFiles`. Link tới spec |
| Bước 3.1, mục 3.4 | Kiểm tra lại trạng thái trong `UPDATE ... WHERE status IN (...)`, không dùng khoá |
| Bước 3.1, mục 5 và dòng 1716 | `R2_*` đổi thành `S3_*` |
| Phụ lục env, dòng 2441–2443 | `S3_ENDPOINT_URL` (`https://<ACCOUNT_ID>.r2.cloudflarestorage.com`), `S3_BUCKET`, `S3_ACCESS_KEY_ID` và `S3_SECRET_ACCESS_KEY` (🔑 chỉ bucket ảnh), `MEDIA_BASE_URL` |
| Dòng 2492, Dockerfile mẫu | Bỏ `&& install -d -o app /srv/uploads` |
| Workflow CI mẫu (job `test`) | Thêm step `docker compose run --rm minio-init` trước bước chạy pytest. Service của GitHub Actions không truyền được `command` cho MinIO |

- [ ] **Step 2: Sửa `docs/scenarios.md` và `docs/api.md`**

- `scenarios.md` #41: `✅ Poster cũ bị xoá sau khi poster mới được lưu`.
- `scenarios.md` #42: `✅ Poster nằm trên object storage, mọi instance cùng thấy`.
- `api.md`: ở mục `POST /events/{event_id}/poster` thêm câu: `` `503 SERVICE_UNAVAILABLE` when poster storage cannot be reached; the event is not changed. ``

- [ ] **Step 3: Kiểm tra**

Run: `grep -n "uploads/\|R2_ACCOUNT_ID\|R2_BUCKET" docs/roadmap.md docs/scenarios.md docs/api.md`
Kết quả đúng: không còn chỗ nào nói dev ghi vào `uploads/`, và không còn tên biến `R2_*` của app. Chỗ nói về R2 làm nơi sao lưu (pgBackRest) giữ nguyên.

- [ ] **Step 4: Commit**

```bash
git add docs/superpowers/specs/2026-12-16-poster-object-storage-design.md docs/superpowers/plans/2026-12-16-poster-object-storage.md docs/scenarios.md
git add -p docs/roadmap.md docs/api.md
git commit -m "docs: posters on MinIO in dev and R2 in production"
```
